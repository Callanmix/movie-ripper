"""Step 3.3: backfill station.db, queue DB, review folders, owned lists.

Dry-run by default at the CLI; every importer is idempotent (upsert by
natural key) and reports matched/unmatched/ambiguous instead of
guessing. Source DBs are opened read-only.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .db import utcnow


def _ro(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _epoch_iso(value) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(
            float(value), tz=timezone.utc
        ).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return None


def _link_title_by_path(con: sqlite3.Connection, path: str) -> int | None:
    row = con.execute(
        "SELECT title_id FROM jellyfin_items WHERE path_local=?",
        (path,),
    ).fetchone()
    if row:
        return row[0]
    # Extras live in Extras/Trailers subfolders beside the feature:
    # link by any ancestor folder that contains a Jellyfin item.
    for ancestor in Path(path).parents:
        if ancestor.name in ("Movies", "Media", "jellyfin", "mnt", ""):
            break
        rows = con.execute(
            "SELECT DISTINCT title_id FROM jellyfin_items"
            " WHERE path_local LIKE ?",
            (str(ancestor) + "/%",),
        ).fetchall()
        if len(rows) == 1:
            return rows[0][0]
        if len(rows) > 1:
            return None
        # File-only title already created for a feature in this folder.
        rows = con.execute(
            "SELECT DISTINCT title_id FROM files"
            " WHERE title_id IS NOT NULL AND path LIKE ?",
            (str(ancestor) + "/%",),
        ).fetchall()
        if len(rows) == 1:
            return rows[0][0]
    return None


_FOLDER_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<year>\d{4})\)\s*$")


def _file_only_title(con, path: str) -> int | None:
    """Feature file Jellyfin does not list: create/find a title from
    its 'Title (Year)' folder so lookup still answers for it, with
    metadata_source='filesystem' and medium confidence. Jellyfin
    remains truth for library membership (no jellyfin_items row)."""
    folder = Path(path).parent
    if folder.name.lower() in ("extras", "trailers", "featurettes"):
        folder = folder.parent
    match = _FOLDER_RE.match(folder.name)
    if not match:
        return None
    title, year = match.group("title").strip(), int(match.group("year"))
    row = con.execute(
        "SELECT id FROM titles WHERE kind='movie'"
        " AND lower(title)=lower(?) AND year=?",
        (title, year),
    ).fetchone()
    if row:
        return row[0]
    now = utcnow()
    cur = con.execute(
        "INSERT INTO titles (kind, title, year, metadata_source,"
        " confidence, created_at, updated_at)"
        " VALUES ('movie', ?, ?, 'filesystem', 'medium', ?, ?)",
        (title, year, now, now),
    )
    return cur.lastrowid


def backfill_station(con, station_db: str | Path) -> dict:
    """station.db jobs -> files + transcode_jobs mirror."""
    src = _ro(station_db)
    counts = {"jobs": 0, "files_upserted": 0, "linked_to_title": 0,
              "unlinked": 0, "by_status": {}}
    now = utcnow()
    try:
        rows = src.execute("SELECT * FROM jobs").fetchall()
    finally:
        src.close()
    for job in rows:
        counts["jobs"] += 1
        counts["by_status"][job["status"]] = (
            counts["by_status"].get(job["status"], 0) + 1
        )
        info = {}
        try:
            info = json.loads(job["info"] or "{}")
        except json.JSONDecodeError:
            pass
        title_id = _link_title_by_path(con, job["path"])
        if title_id is None and job["kind"] == "feature":
            title_id = _file_only_title(con, job["path"])
            if title_id:
                counts["file_only_titles"] = (
                    counts.get("file_only_titles", 0) + 1)
        if title_id:
            counts["linked_to_title"] += 1
        else:
            counts["unlinked"] += 1
        role = "feature" if job["kind"] == "feature" else "extra"
        con.execute(
            "INSERT INTO files (title_id, path, role, size_bytes,"
            " duration_seconds, container, video_codec, width, height,"
            " audio_json, subtitle_json, probe_json, source, confidence,"
            " first_seen_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'station',"
            " 'high', ?, ?)"
            " ON CONFLICT(path) DO UPDATE SET"
            "  title_id=COALESCE(files.title_id, excluded.title_id),"
            "  role=excluded.role, size_bytes=excluded.size_bytes,"
            "  duration_seconds=excluded.duration_seconds,"
            "  probe_json=excluded.probe_json,"
            "  last_seen_at=excluded.last_seen_at",
            (
                title_id, job["path"], role, job["size_bytes"],
                job["duration"], info.get("container"),
                info.get("video_codec"), info.get("width"),
                info.get("height"),
                json.dumps(info.get("audio") or []),
                json.dumps(info.get("subtitles") or []),
                json.dumps(info), now, now,
            ),
        )
        file_id = con.execute(
            "SELECT id FROM files WHERE path=?", (job["path"],)
        ).fetchone()[0]
        counts["files_upserted"] += 1
        job_class = f"{job['cls']}_{job['kind']}"
        con.execute(
            "INSERT INTO transcode_jobs (file_id, station_job_id, profile,"
            " job_class, status, input_path, output_path, input_bytes,"
            " output_bytes, started_at, finished_at, peak_temp_c, error,"
            " raw_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(station_job_id) DO UPDATE SET"
            "  file_id=excluded.file_id, status=excluded.status,"
            "  output_path=excluded.output_path,"
            "  output_bytes=excluded.output_bytes,"
            "  finished_at=excluded.finished_at,"
            "  peak_temp_c=excluded.peak_temp_c, error=excluded.error,"
            "  raw_json=excluded.raw_json",
            (
                file_id, job["id"], job_class, job_class, job["status"],
                job["path"], job["out_path"], job["size_bytes"],
                job["out_size"], _epoch_iso(job["started_at"]),
                _epoch_iso(job["finished_at"]), job["peak_temp"],
                job["error"],
                json.dumps({k: job[k] for k in job.keys()
                            if k != "info"}),
            ),
        )
    return counts


_TMDB_RE = re.compile(r'"(?:tmdb_id|tmdbId|tmdb)"\s*:\s*"?(\d+)')


def _tmdb_from_metadata(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for key, value in cur.items():
                    if key.lower() in ("tmdb_id", "tmdbid", "tmdb") and value:
                        try:
                            return int(str(value).strip())
                        except ValueError:
                            pass
                    stack.append(value)
            elif isinstance(cur, list):
                stack.extend(cur)
    except (json.JSONDecodeError, TypeError):
        match = _TMDB_RE.search(raw)
        if match:
            return int(match.group(1))
    return None


_STOP = {"disc", "dvd", "bluray", "blu", "ray", "ws", "fs", "na",
         "region", "movie", "feature", "the", "a", "an"}


def _norm_title(text):
    tokens = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    tokens = [t for t in tokens if t not in _STOP
              and not re.fullmatch(r"(d|disc)?\d{1,2}", t)]
    return " ".join(tokens)


def _match_rip_title(con, candidates):
    titles = {}
    for tid, title, has_jf in con.execute(
            "SELECT t.id, t.title, EXISTS(SELECT 1 FROM jellyfin_items j"
            " WHERE j.title_id=t.id AND j.missing_since IS NULL)"
            " FROM titles t WHERE t.kind='movie' ORDER BY 3 DESC, t.id"):
        titles.setdefault(_norm_title(title), []).append(tid)
    for cand in candidates:
        if not cand:
            continue
        m = re.search(r"([^/\\]+?)\s*\(\d{4}\)", cand)
        probes = [m.group(1)] if m else []
        probes.append(Path(cand).name if "/" in cand else cand)
        for probe in probes:
            key = _norm_title(probe)
            if key and key not in ("unknown", "audio cd") and titles.get(key):
                return titles[key][0]
    return None


def backfill_queue(con, queue_db: str | Path) -> dict:
    """Queue DB discs/rips -> discs/rips; events summarized, not copied.

    Full event/log ingestion is deliberately NOT done (that bloated
    the old DB); counts land in the report and one summary event row.
    """
    src = _ro(queue_db)
    counts = {"discs": 0, "rips": 0, "rips_linked_title": 0,
              "rips_unlinked": 0, "events_in_source": 0}
    try:
        discs = src.execute("SELECT * FROM discs").fetchall()
        rips = src.execute("SELECT * FROM rips").fetchall()
        try:
            counts["events_in_source"] = src.execute(
                "SELECT COUNT(*) FROM events"
            ).fetchone()[0]
        except sqlite3.Error:
            pass
    finally:
        src.close()

    disc_map: dict[str, int] = {}
    for disc in discs:
        counts["discs"] += 1
        meta = disc["metadata_json"] or "{}"
        disc_type = "unknown"
        lowered = (disc["label"] or "").lower() + meta.lower()
        if "bluray" in lowered or "blu-ray" in lowered or "bdmv" in lowered:
            disc_type = "bluray"
        elif "dvd" in lowered or "video_ts" in lowered:
            disc_type = "dvd"
        con.execute(
            "INSERT INTO discs (legacy_disc_key, label, disc_type,"
            " first_seen_at, last_seen_at, raw_json)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(legacy_disc_key) WHERE legacy_disc_key IS NOT NULL"
            " DO UPDATE SET"
            "  label=excluded.label, last_seen_at=excluded.last_seen_at,"
            "  raw_json=excluded.raw_json",
            (
                str(disc["id"]), disc["label"], disc_type,
                disc["created_at"], disc["updated_at"],
                json.dumps({"status": disc["status"],
                            "device_path": disc["device_path"],
                            "metadata_json": meta}),
            ),
        )
        disc_map[str(disc["id"])] = con.execute(
            "SELECT id FROM discs WHERE legacy_disc_key=?",
            (str(disc["id"]),),
        ).fetchone()[0]

    for rip in rips:
        counts["rips"] += 1
        tmdb = _tmdb_from_metadata(rip["metadata_json"])
        title_id = None
        if not tmdb:
            try:
                meta = json.loads(rip["metadata_json"] or "{}")
            except json.JSONDecodeError:
                meta = {}
            candidates = [str(meta.get("disc_label") or ""),
                          str(meta.get("run_dir") or ""),
                          str(rip["output_dir"] or "")]
            title_id = _match_rip_title(con, candidates)
            if title_id:
                counts["rips_linked_by_label"] = (
                    counts.get("rips_linked_by_label", 0) + 1)
        if tmdb:
            row = con.execute(
                "SELECT id FROM titles WHERE kind='movie' AND tmdb_id=?",
                (tmdb,),
            ).fetchone()
            title_id = row[0] if row else None
        if title_id:
            counts["rips_linked_title"] += 1
        else:
            counts["rips_unlinked"] += 1
        con.execute(
            "INSERT INTO rips (disc_id, title_id, legacy_rip_id, status,"
            " started_at, finished_at, output_path, raw_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(legacy_rip_id) DO UPDATE SET"
            "  disc_id=excluded.disc_id,"
            "  title_id=COALESCE(excluded.title_id, rips.title_id),"
            "  status=excluded.status,"
            "  finished_at=excluded.finished_at,"
            "  output_path=excluded.output_path,"
            "  raw_json=excluded.raw_json",
            (
                disc_map.get(str(rip["disc_id"])), title_id, rip["id"],
                rip["status"], rip["started_at"], rip["completed_at"],
                rip["output_dir"],
                json.dumps({"metadata_json": rip["metadata_json"],
                            "tmdb_id": tmdb}),
            ),
        )
    return counts


def backfill_review_folders(con, roots: list[str | Path]) -> dict:
    """pending_review / partial_recovery folders -> review_items."""
    counts = {"roots_checked": 0, "items": 0}
    for root in roots:
        root_path = Path(root)
        counts["roots_checked"] += 1
        if not root_path.is_dir():
            continue
        state = "partial" if "partial" in root_path.name else "pending"
        for entry in sorted(root_path.iterdir()):
            counts["items"] += 1
            con.execute(
                "INSERT INTO review_items (state, path, raw_json)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET state=excluded.state",
                (state, str(entry),
                 json.dumps({"root": str(root_path),
                             "is_dir": entry.is_dir()})),
            )
    return counts


def _import_owned_rows(con, rows, source: str,
                       default_state: str = "unknown") -> dict:
    """rows: iterable of dicts title/year/format/state/location.

    Conflicts are reported, never overwritten silently: an existing
    row for the same title+source+year keeps its state.
    """
    counts = {"rows": 0, "inserted": 0, "existing": 0,
              "linked_title": 0, "ambiguous": 0}
    now = utcnow()
    for row in rows:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        counts["rows"] += 1
        year = row.get("year")
        matches = con.execute(
            "SELECT id FROM titles WHERE kind='movie'"
            " AND lower(title)=lower(?) AND (? IS NULL OR year=?)",
            (title, year, year),
        ).fetchall()
        title_id = matches[0][0] if len(matches) == 1 else None
        if len(matches) > 1:
            counts["ambiguous"] += 1
        elif title_id:
            counts["linked_title"] += 1
        existing = con.execute(
            "SELECT id FROM owned_discs WHERE lower(title_text)=lower(?)"
            " AND source=? AND year IS ?",
            (title, source, year),
        ).fetchone()
        if existing:
            counts["existing"] += 1
            continue
        con.execute(
            "INSERT INTO owned_discs (title_id, title_text, year,"
            " format, state, location, source, confidence,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'medium', ?, ?)",
            (
                title_id, title, year,
                (row.get("format") or "").strip() or None,
                (row.get("state") or "").strip() or default_state,
                (row.get("location") or "").strip() or None,
                source, now, now,
            ),
        )
        counts["inserted"] += 1
    return counts


def backfill_owned_csv(con, csv_path: str | Path, source: str,
                       default_state: str = "unknown") -> dict:
    """Owned-disc list CSV (title[,year,format,state,location])."""
    rows = []
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            year_raw = (row.get("year") or row.get("Year") or "").strip()
            rows.append({
                "title": row.get("title") or row.get("Title") or "",
                "year": int(year_raw) if year_raw.isdigit() else None,
                "format": row.get("format") or "",
                "state": row.get("state") or "",
                "location": row.get("location") or "",
            })
    return _import_owned_rows(con, rows, source, default_state)


_OWNED_LINE_RE = re.compile(r"^(.*?)\s*\((\d{4})\)\s*$")


def parse_owned_text(text: str) -> list[dict]:
    """Plain list, one disc per line: 'Title (Year)' or 'Title'.

    Blank lines and # comments are skipped. This is the HAVE-list /
    rip-pile format Callan already keeps.
    """
    rows = []
    for line in text.splitlines():
        line = line.strip().lstrip("-* ").strip()
        if not line or line.startswith("#"):
            continue
        match = _OWNED_LINE_RE.match(line)
        if match:
            rows.append({"title": match.group(1).strip(),
                         "year": int(match.group(2))})
        else:
            rows.append({"title": line, "year": None})
    return rows


def backfill_owned_text(con, text_path: str | Path, source: str,
                        default_state: str = "unknown") -> dict:
    text = Path(text_path).read_text(encoding="utf-8-sig",
                                     errors="replace")
    return _import_owned_rows(con, parse_owned_text(text), source,
                              default_state)


def merge_duplicate_titles(con) -> dict:
    """Merge filesystem titles into Jellyfin titles with same name+year."""
    merged = 0
    rows = con.execute(
        "SELECT t.id, t.title, t.year,"
        " EXISTS(SELECT 1 FROM jellyfin_items j WHERE j.title_id=t.id"
        "        AND j.missing_since IS NULL) AS has_jf"
        " FROM titles t WHERE t.kind='movie'").fetchall()
    groups = {}
    for tid, title, year, has_jf in rows:
        groups.setdefault((_norm_title(title), year), []).append((tid, has_jf))
    for (_key, _year), members in groups.items():
        jf = [tid for tid, has in members if has]
        if len(jf) != 1:
            continue
        keep = jf[0]
        for tid, has in members:
            if tid == keep or has:
                continue
            for table in ("files", "rips", "owned_discs", "external_refs"):
                con.execute(
                    f"UPDATE {table} SET title_id=? WHERE title_id=?",
                    (keep, tid))
            con.execute("DELETE FROM titles WHERE id=?", (tid,))
            merged += 1
    return {"titles_merged": merged}


def reconcile_report(con, movies_dir: str | Path | None = None) -> dict:
    """Acceptance-gate numbers: what matches, what does not, and why."""
    def one(sql, params=()):
        return con.execute(sql, params).fetchone()[0]

    report = {
        "titles": one("SELECT COUNT(*) FROM titles"),
        "jellyfin_items_live": one(
            "SELECT COUNT(*) FROM jellyfin_items WHERE missing_since IS NULL"),
        "jellyfin_items_tombstoned": one(
            "SELECT COUNT(*) FROM jellyfin_items WHERE missing_since IS NOT NULL"),
        "jellyfin_items_without_tmdb": one(
            "SELECT COUNT(*) FROM jellyfin_items ji JOIN titles t"
            " ON t.id=ji.title_id WHERE ji.missing_since IS NULL"
            " AND t.tmdb_id IS NULL"),
        "duplicate_tmdb_titles": one(
            "SELECT COUNT(*) FROM (SELECT tmdb_id FROM jellyfin_items ji"
            " JOIN titles t ON t.id=ji.title_id"
            " WHERE ji.missing_since IS NULL AND t.tmdb_id IS NOT NULL"
            " GROUP BY t.tmdb_id HAVING COUNT(*) > 1)"),
        "files": one("SELECT COUNT(*) FROM files"),
        "files_linked_title": one(
            "SELECT COUNT(*) FROM files WHERE title_id IS NOT NULL"),
        "files_unlinked": one(
            "SELECT COUNT(*) FROM files WHERE title_id IS NULL"),
        "feature_files_not_in_jellyfin": one(
            "SELECT COUNT(*) FROM files f WHERE f.role='feature'"
            " AND NOT EXISTS (SELECT 1 FROM jellyfin_items ji"
            "  WHERE ji.path_local=f.path AND ji.missing_since IS NULL)"),
        "jellyfin_items_without_file_record": one(
            "SELECT COUNT(*) FROM jellyfin_items ji"
            " WHERE ji.missing_since IS NULL AND NOT EXISTS"
            " (SELECT 1 FROM files f WHERE f.path=ji.path_local)"),
        "discs": one("SELECT COUNT(*) FROM discs"),
        "rips": one("SELECT COUNT(*) FROM rips"),
        "rips_linked_title": one(
            "SELECT COUNT(*) FROM rips WHERE title_id IS NOT NULL"),
        "review_pending": one(
            "SELECT COUNT(*) FROM review_items WHERE state='pending'"),
        "transcode_jobs": one("SELECT COUNT(*) FROM transcode_jobs"),
        "transcode_by_status": {
            r[0]: r[1] for r in con.execute(
                "SELECT status, COUNT(*) FROM transcode_jobs GROUP BY status")
        },
        "owned_discs": one("SELECT COUNT(*) FROM owned_discs"),
        "owned_unlinked": one(
            "SELECT COUNT(*) FROM owned_discs WHERE title_id IS NULL"),
        "external_refs": one("SELECT COUNT(*) FROM external_refs"),
        "health_open": one(
            "SELECT COUNT(*) FROM health_checks WHERE resolved_at IS NULL"
            " AND status IN ('warn','error')"),
    }
    if movies_dir and Path(movies_dir).is_dir():
        folders = [p for p in Path(movies_dir).iterdir() if p.is_dir()]
        known = {
            Path(r[0]).parent.name
            for r in con.execute(
                "SELECT path_local FROM jellyfin_items"
                " WHERE missing_since IS NULL AND path_local IS NOT NULL")
        }
        unknown = sorted(p.name for p in folders if p.name not in known)
        report["movies_folders_on_disk"] = len(folders)
        report["folders_not_in_jellyfin_count"] = len(unknown)
        report["folders_not_in_jellyfin_sample"] = unknown[:25]
    return report
