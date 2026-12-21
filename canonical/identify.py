"""Identify movie folders Jellyfin does not list.

For each folder on disk with no live Jellyfin item: list its
feature files, check the canonical title/TMDB evidence, ask TMDB
(when a key is set) for the likely match, and flag naming problems
(missing year, ambiguous remake). With --scan, trigger a Jellyfin
library scan first and re-check after a wait. Renames are only
proposed, never applied here -- folder names are Callan's call.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg",
              ".mpeg", ".ts", ".m2ts"}
YEAR_RE = re.compile(r"\((\d{4})\)\s*$")


def folders_not_in_jellyfin(con, movies_dir) -> list[str]:
    movies_dir = Path(movies_dir)
    if not movies_dir.is_dir():
        return []
    known = {
        Path(r[0]).parent.name
        for r in con.execute(
            "SELECT path_local FROM jellyfin_items"
            " WHERE missing_since IS NULL AND path_local IS NOT NULL")
    }
    return sorted(p.name for p in movies_dir.iterdir()
                  if p.is_dir() and p.name not in known)


def parse_folder(name: str) -> tuple[str, int | None]:
    m = YEAR_RE.search(name)
    if m:
        return name[:m.start()].strip(), int(m.group(1))
    return name.strip(), None


def tmdb_search(title: str, year: int | None, api_key: str,
                opener=None) -> list[dict]:
    params = {"api_key": api_key, "query": title}
    if year:
        params["year"] = str(year)
    url = ("https://api.themoviedb.org/3/search/movie?"
           + urllib.parse.urlencode(params))
    open_fn = opener or (lambda u: urllib.request.urlopen(u, timeout=15))
    with open_fn(url) as resp:
        data = json.loads(resp.read().decode())
    return [{"tmdb_id": r["id"], "title": r.get("title"),
             "year": (r.get("release_date") or "")[:4] or None,
             "popularity": r.get("popularity")}
            for r in data.get("results", [])[:5]]


def diagnose_folder(con, movies_dir, folder: str,
                    env: dict | None = None) -> dict:
    env = env or {}
    title, year = parse_folder(folder)
    path = Path(movies_dir) / folder
    files = sorted(p.name for p in path.iterdir()
                   if p.is_file() and p.suffix.lower() in VIDEO_EXTS) \
        if path.is_dir() else []
    row = con.execute(
        "SELECT id, title, year, tmdb_id FROM titles"
        " WHERE lower(title)=lower(?)"
        " AND (? IS NULL OR year IS NULL OR year=?)"
        " ORDER BY tmdb_id IS NULL LIMIT 1",
        (title, year, year)).fetchone()
    problems = []
    if not files:
        problems.append("no video files in folder")
    if year is None:
        problems.append("folder name has no (Year) -- Jellyfin may"
                        " match the wrong remake or skip it")
    if len(files) > 1:
        problems.append(f"{len(files)} video files (multi-part or"
                        " extras at top level can confuse matching)")
    report = {
        "folder": folder, "title": title, "year": year,
        "video_files": files,
        "canonical_title": ({"id": row[0], "title": row[1],
                             "year": row[2], "tmdb_id": row[3]}
                            if row else None),
        "problems": problems,
    }
    key = env.get("TMDB_API_KEY") or ""
    if key:
        try:
            report["tmdb_candidates"] = tmdb_search(title, year, key)
        except Exception as exc:
            report["tmdb_error"] = f"{type(exc).__name__}: {exc}"
    if year is None and report.get("tmdb_candidates"):
        top = report["tmdb_candidates"][0]
        if top.get("year"):
            report["proposed_folder"] = f"{top['title']} ({top['year']})"
    return report


def identify_missing(con, movies_dir, env: dict | None = None) -> dict:
    folders = folders_not_in_jellyfin(con, movies_dir)
    return {"count": len(folders),
            "folders": [diagnose_folder(con, movies_dir, f, env)
                        for f in folders]}
