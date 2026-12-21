"""Step 3.5 backend: library list, lookup badges, copy/export.

The dashboard (existing station/dashboard.py, Callan's file) will call
these; building them as pure query functions keeps UI work separate
and testable. One DB read source only -- no Jellyfin calls here.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3


def library(con: sqlite3.Connection, query: str | None = None,
            year: int | None = None, missing: bool = False,
            duplicates_only: bool = False,
            sort: str = "title", limit: int = 1000) -> list[dict]:
    sql = (
        "SELECT t.id, t.title, t.year, t.tmdb_id, t.imdb_id,"
        " t.runtime_minutes, t.poster_path,"
        " ji.jellyfin_id, ji.path_local, ji.date_added,"
        " ji.missing_since,"
        " (SELECT COUNT(*) FROM jellyfin_items j2 JOIN titles t2"
        "   ON t2.id=j2.title_id WHERE t2.tmdb_id=t.tmdb_id"
        "   AND t.tmdb_id IS NOT NULL AND j2.missing_since IS NULL)"
        "  AS versions,"
        " (SELECT status FROM transcode_jobs tj JOIN files f"
        "   ON f.id=tj.file_id WHERE f.title_id=t.id"
        "   ORDER BY tj.id DESC LIMIT 1) AS transcode_status"
        " FROM jellyfin_items ji JOIN titles t ON t.id=ji.title_id"
        " WHERE ji.media_type='movie'"
    )
    params: list = []
    if not missing:
        sql += " AND ji.missing_since IS NULL"
    if query:
        sql += " AND lower(t.title) LIKE ?"
        params.append(f"%{query.lower()}%")
    if year:
        sql += " AND t.year=?"
        params.append(year)
    order = {
        "title": "COALESCE(t.sort_title, t.title)",
        "year": "t.year DESC, t.title",
        "added": "ji.date_added DESC",
    }.get(sort, "t.title")
    sql += f" ORDER BY {order} LIMIT ?"
    params.append(limit)
    rows = [dict(r) for r in con.execute(sql, params)]
    if duplicates_only:
        rows = [r for r in rows if (r["versions"] or 0) > 1]
    return rows


def _badges(con, title_id: int) -> list[str]:
    badges = []
    if con.execute(
        "SELECT 1 FROM jellyfin_items WHERE title_id=?"
        " AND missing_since IS NULL", (title_id,),
    ).fetchone():
        badges.append("In Jellyfin")
    elif con.execute(
        "SELECT 1 FROM jellyfin_items WHERE title_id=?", (title_id,),
    ).fetchone():
        badges.append("Missing from Jellyfin")
    row = con.execute(
        "SELECT tj.status FROM transcode_jobs tj JOIN files f"
        " ON f.id=tj.file_id WHERE f.title_id=?"
        " ORDER BY tj.id DESC LIMIT 1", (title_id,),
    ).fetchone()
    if row and row[0] in ("queued", "running"):
        badges.append("Transcoding")
    if "In Jellyfin" not in badges and con.execute(
        "SELECT 1 FROM files WHERE title_id=? AND role='feature'",
        (title_id,),
    ).fetchone():
        badges.append("File on disk, not in Jellyfin")
    for state, label in (("keep", "Owned disc"), ("sell", "In sell pile"),
                         ("unknown", "Owned disc")):
        if con.execute(
            "SELECT 1 FROM owned_discs WHERE title_id=? AND state=?",
            (title_id, state),
        ).fetchone():
            if label not in badges:
                badges.append(label)
    for system, label in (("jellyseerr", "Requested"),
                          ("radarr", "Monitored")):
        if con.execute(
            "SELECT 1 FROM external_refs WHERE title_id=? AND system=?",
            (title_id, system),
        ).fetchone():
            badges.append(label)
    return badges


def lookup(con: sqlite3.Connection, text: str, limit: int = 20) -> dict:
    """Quick lookup: FTS first, substring fallback, badges per hit.

    Returns {query, results:[{title,year,tmdb_id,badges,...}], found}.
    'Not found' is a first-class answer for disc-shopping checks.
    """
    text = (text or "").strip()
    if not text:
        return {"query": text, "results": [], "found": False}
    ids: list[int] = []
    fts_query = " ".join(
        f'"{token}"*' for token in re.findall(r"[\w']+", text)
    )
    if fts_query:
        try:
            ids = [r[0] for r in con.execute(
                "SELECT rowid FROM titles_fts WHERE titles_fts MATCH ?"
                " ORDER BY rank LIMIT ?",
                (fts_query, limit),
            )]
        except sqlite3.Error:
            ids = []
    if not ids:
        ids = [r[0] for r in con.execute(
            "SELECT id FROM titles WHERE lower(title) LIKE ? LIMIT ?",
            (f"%{text.lower()}%", limit),
        )]
    # Drop collection/boxset pseudo-titles (only tombstoned
    # /config/data/collections items, no files).
    ids = [i for i in ids if not con.execute(
        "SELECT 1 FROM jellyfin_items WHERE title_id=?"
        " AND path_local LIKE '/config/%'", (i,)).fetchone()
        or con.execute(
            "SELECT 1 FROM files WHERE title_id=?", (i,)).fetchone()]
    results = []
    for title_id in ids:
        row = con.execute(
            "SELECT id, title, year, tmdb_id, imdb_id, poster_path,"
            " confidence FROM titles WHERE id=?",
            (title_id,),
        ).fetchone()
        if not row:
            continue
        entry = dict(row)
        jf = con.execute(
            "SELECT jellyfin_id FROM jellyfin_items WHERE title_id=?"
            " AND missing_since IS NULL LIMIT 1", (title_id,)).fetchone()
        entry["jellyfin_id"] = jf[0] if jf else None
        entry["external"] = {
            r[0]: r[1] for r in con.execute(
                "SELECT system, external_id FROM external_refs"
                " WHERE title_id=?", (title_id,))}
        entry["badges"] = _badges(con, title_id)
        if not entry["badges"]:
            entry["badges"] = ["Possible match"]
        results.append(entry)
    seen_titles = {r["id"] for r in results}
    for row in con.execute(
            "SELECT id, title_id, title_text, year, state, format"
            " FROM owned_discs WHERE lower(title_text) LIKE ?"
            " ORDER BY title_text LIMIT ?",
            (f"%{text.lower()}%", limit)):
        if row["title_id"] in seen_titles:
            continue
        label = "In sell pile" if row["state"] == "sell" else "Owned disc"
        results.append({
            "id": None, "title": row["title_text"], "year": row["year"],
            "tmdb_id": None, "imdb_id": None, "poster_path": None,
            "confidence": "medium", "jellyfin_id": None, "external": {},
            "badges": [label] + ([row["format"]] if row["format"] else []),
        })
    return {"query": text, "results": results, "found": bool(results)}


def export_list(rows: list[dict], fmt: str = "plain") -> str:
    """Copy/export formats: plain 'Title (Year)', csv, tsv, json."""
    if fmt == "json":
        return json.dumps(
            [{"title": r["title"], "year": r.get("year"),
              "tmdb_id": r.get("tmdb_id")} for r in rows],
            indent=2,
        )
    if fmt in ("csv", "tsv"):
        buf = io.StringIO()
        writer = csv.writer(
            buf, delimiter="," if fmt == "csv" else "\t",
            lineterminator="\n",
        )
        writer.writerow(["title", "year", "tmdb_id", "imdb_id"])
        for r in rows:
            writer.writerow([r["title"], r.get("year") or "",
                             r.get("tmdb_id") or "",
                             r.get("imdb_id") or ""])
        return buf.getvalue()
    lines = []
    for r in rows:
        lines.append(
            f"{r['title']} ({r['year']})" if r.get("year") else r["title"]
        )
    return "\n".join(lines) + ("\n" if lines else "")
