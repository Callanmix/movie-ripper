"""Steps 3.6/3.7 backend: Seerr/Radarr/Sonarr read-only sync + health.

External systems win their own facts (requests, monitored state);
this module only mirrors them into external_refs / health_checks.
Nothing here writes to Seerr/Radarr/Sonarr.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .db import utcnow
from .env import reachable_url


def _get_json(url: str, headers: dict, timeout: float = 10):
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8", "replace"))


def _title_by_tmdb(con, tmdb_id) -> int | None:
    if not tmdb_id:
        return None
    row = con.execute(
        "SELECT id FROM titles WHERE kind='movie' AND tmdb_id=?",
        (int(tmdb_id),),
    ).fetchone()
    return row[0] if row else None


def _upsert_ref(con, system, external_id, status, monitored, has_file,
                raw, title_id):
    con.execute(
        "INSERT INTO external_refs (title_id, system, external_id, status,"
        " monitored, has_file, raw_json, last_seen_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(system, external_id) DO UPDATE SET"
        "  title_id=COALESCE(excluded.title_id, external_refs.title_id),"
        "  status=excluded.status, monitored=excluded.monitored,"
        "  has_file=excluded.has_file, raw_json=excluded.raw_json,"
        "  last_seen_at=excluded.last_seen_at",
        (title_id, system, str(external_id), status, monitored, has_file,
         json.dumps(raw)[:8000], utcnow()),
    )


def sync_radarr(con, base_url: str, api_key: str) -> dict:
    _code, movies = _get_json(
        base_url.rstrip("/") + "/api/v3/movie", {"X-Api-Key": api_key})
    counts = {"movies": len(movies), "linked": 0}
    for movie in movies:
        title_id = _title_by_tmdb(con, movie.get("tmdbId"))
        counts["linked"] += bool(title_id)
        _upsert_ref(
            con, "radarr", movie.get("id"),
            "has_file" if movie.get("hasFile") else "monitored"
            if movie.get("monitored") else "unmonitored",
            1 if movie.get("monitored") else 0,
            1 if movie.get("hasFile") else 0,
            {"title": movie.get("title"), "year": movie.get("year"),
             "tmdbId": movie.get("tmdbId"), "path": movie.get("path")},
            title_id,
        )
    return counts


def sync_sonarr(con, base_url: str, api_key: str) -> dict:
    _code, series = _get_json(
        base_url.rstrip("/") + "/api/v3/series", {"X-Api-Key": api_key})
    counts = {"series": len(series)}
    for show in series:
        _upsert_ref(
            con, "sonarr", show.get("id"),
            "monitored" if show.get("monitored") else "unmonitored",
            1 if show.get("monitored") else 0, None,
            {"title": show.get("title"), "year": show.get("year"),
             "tvdbId": show.get("tvdbId"), "path": show.get("path")},
            None,  # shows library sync is a later phase; no title link yet
        )
    return counts


def sync_seerr(con, base_url: str, api_key: str) -> dict:
    counts = {"requests": 0, "linked": 0}
    skip = 0
    while True:
        _code, data = _get_json(
            base_url.rstrip("/")
            + f"/api/v1/request?take=100&skip={skip}",
            {"X-Api-Key": api_key},
        )
        results = data.get("results") or []
        for request in results:
            counts["requests"] += 1
            media = request.get("media") or {}
            title_id = _title_by_tmdb(con, media.get("tmdbId"))
            counts["linked"] += bool(title_id)
            status_map = {1: "pending", 2: "approved", 3: "declined"}
            _upsert_ref(
                con, "jellyseerr", request.get("id"),
                status_map.get(request.get("status"),
                               str(request.get("status"))),
                None, None,
                {"mediaType": media.get("mediaType"),
                 "tmdbId": media.get("tmdbId"),
                 "mediaStatus": media.get("status")},
                title_id,
            )
        total = (data.get("pageInfo") or {}).get("results", counts["requests"])
        skip += len(results)
        if not results or skip >= total:
            return counts


# ---------------------------------------------------------------- health

def record_health(con, system: str, check_key: str, status: str,
                  summary: str, detail: str | None = None,
                  raw: dict | None = None) -> str:
    """Upsert one open health row; resolve it when status returns ok.

    Returns 'opened'|'updated'|'resolved'|'ok' for alert decisions.
    """
    now = utcnow()
    open_row = con.execute(
        "SELECT id, status FROM health_checks WHERE system=? AND check_key=?"
        " AND resolved_at IS NULL",
        (system, check_key),
    ).fetchone()
    if status == "ok":
        if open_row:
            con.execute(
                "UPDATE health_checks SET status='ok', summary=?,"
                " last_seen_at=?, resolved_at=? WHERE id=?",
                (summary, now, now, open_row[0]),
            )
            return "resolved"
        return "ok"
    if open_row:
        con.execute(
            "UPDATE health_checks SET status=?, summary=?, detail=?,"
            " last_seen_at=?, raw_json=? WHERE id=?",
            (status, summary, detail, now,
             json.dumps(raw or {})[:8000], open_row[0]),
        )
        return "updated"
    con.execute(
        "INSERT INTO health_checks (system, check_key, status, summary,"
        " detail, first_seen_at, last_seen_at, raw_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (system, check_key, status, summary, detail, now, now,
         json.dumps(raw or {})[:8000]),
    )
    return "opened"


def _probe(name: str, url: str, headers: dict) -> dict:
    try:
        code, data = _get_json(url, headers, timeout=8)
        return {"system": name, "status": "ok" if code == 200 else "error",
                "summary": f"{name} API HTTP {code}", "data": data}
    except Exception as exc:  # dead port, timeout, bad key: all health data
        return {"system": name, "status": "error",
                "summary": f"{name} API unreachable: {type(exc).__name__}",
                "data": None}


def collect_health(con, env: dict, db_path: Path,
                   movies_dir: str = "/mnt/jellyfin/Media/Movies",
                   pause_file: str = "data/station/PAUSE",
                   stale_after_minutes: int = 60) -> list[dict]:
    """Run all collectors, write health_checks, return card dicts."""
    cards: list[dict] = []

    def add(system, key, status, summary, detail=None, raw=None):
        transition = record_health(con, system, key, status, summary,
                                   detail, raw)
        cards.append({"system": system, "check": key, "status": status,
                      "summary": summary, "transition": transition})

    probes = []
    if env.get("JELLYFIN_URL") and env.get("JELLYFIN_API_KEY"):
        probes.append(_probe(
            "jellyfin",
            reachable_url(env["JELLYFIN_URL"]).rstrip("/") + "/System/Info",
            {"Authorization": f'MediaBrowser Token="{env["JELLYFIN_API_KEY"]}"'}))
    if env.get("JELLYSEERR_URL") and env.get("JELLYSEERR_API_KEY"):
        probes.append(_probe(
            "seerr", env["JELLYSEERR_URL"].rstrip("/") + "/api/v1/status",
            {"X-Api-Key": env["JELLYSEERR_API_KEY"]}))
    for name, url_key, key_key in (
            ("radarr", "RADARR_URL", "RADARR_API_KEY"),
            ("sonarr", "SONARR_URL", "SONARR_API_KEY")):
        if env.get(url_key) and env.get(key_key):
            probes.append(_probe(
                name, env[url_key].rstrip("/") + "/api/v3/system/status",
                {"X-Api-Key": env[key_key]}))
            # Arr health entries become their own cards.
            try:
                _c, entries = _get_json(
                    env[url_key].rstrip("/") + "/api/v3/health",
                    {"X-Api-Key": env[key_key]}, timeout=8)
                seen = set()
                for entry in entries:
                    check = f"health:{entry.get('source') or entry.get('type')}"
                    seen.add(check)
                    add(name, check,
                        "error" if entry.get("type") == "error" else "warn",
                        f"{name}: {entry.get('message') or check}",
                        entry.get("wikiUrl"), entry)
                # Resolve arr health rows that disappeared.
                open_rows = con.execute(
                    "SELECT check_key FROM health_checks WHERE system=?"
                    " AND check_key LIKE 'health:%' AND resolved_at IS NULL",
                    (name,),
                ).fetchall()
                for (check,) in open_rows:
                    if check not in seen:
                        add(name, check, "ok", f"{name} health cleared")
            except Exception:
                pass  # probe card above already reports unreachable
    for probe in probes:
        add(probe["system"], "api", probe["status"], probe["summary"])

    # Jellyfin sync staleness.
    row = con.execute(
        "SELECT MAX(finished_at) FROM sync_runs"
        " WHERE source='jellyfin' AND status='ok'"
    ).fetchone()
    last = row[0] if row else None
    if not last:
        add("ripper", "jellyfin_sync", "warn",
            "Jellyfin sync has never completed")
    else:
        age_min = (
            datetime.now(timezone.utc)
            - datetime.fromisoformat(last)
        ).total_seconds() / 60
        add("ripper", "jellyfin_sync",
            "warn" if age_min > stale_after_minutes else "ok",
            f"Last Jellyfin sync {age_min:.0f} min ago")

    # Disk space on the library volume.
    try:
        usage = shutil.disk_usage(movies_dir)
        free_gb = usage.free / 1e9
        add("disk", "library_free",
            "error" if free_gb < 100 else "warn" if free_gb < 500 else "ok",
            f"{free_gb:.0f} GB free on library volume")
    except OSError as exc:
        add("disk", "library_free", "unknown",
            f"Cannot stat {movies_dir}: {exc}")

    # Transcode queue pause state (informational, never auto-unpause).
    paused = Path(pause_file).exists()
    add("ripper", "transcode_queue", "ok",
        "Transcode queue paused" if paused else "Transcode queue running")

    # Canonical DB integrity + backup age.
    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    add("ripper", "canonical_db",
        "ok" if integrity == "ok" else "error",
        f"Canonical DB integrity: {integrity}")
    backups = sorted(db_path.parent.glob("canonical-backup-*.db"))
    if backups:
        age_days = (
            datetime.now(timezone.utc).timestamp()
            - backups[-1].stat().st_mtime
        ) / 86400
        add("ripper", "canonical_backup",
            "warn" if age_days > 7 else "ok",
            f"Last canonical backup {age_days:.1f} days ago")
    else:
        add("ripper", "canonical_backup", "warn",
            "No canonical DB backup yet")

    con.commit()
    return cards


def alert_decisions(cards: list[dict], last_alerted: dict,
                    cooldown_minutes: int = 360) -> list[dict]:
    """Pure function: which cards deserve a Discord alert right now.

    Opened error/warn and resolved transitions alert; repeats inside
    the cooldown do not. Caller persists last_alerted timestamps.
    """
    now = datetime.now(timezone.utc)
    decisions = []
    for card in cards:
        key = f"{card['system']}:{card['check']}"
        if card["transition"] == "resolved":
            decisions.append({**card, "alert": "recovered"})
        elif card["transition"] == "opened" and card["status"] in (
                "warn", "error"):
            decisions.append({**card, "alert": "opened"})
        elif card["transition"] == "updated" and card["status"] == "error":
            last = last_alerted.get(key)
            if not last or (
                now - datetime.fromisoformat(last)
            ).total_seconds() / 60 >= cooldown_minutes:
                decisions.append({**card, "alert": "still_failing"})
    return decisions
