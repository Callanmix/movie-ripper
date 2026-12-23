"""Step 3.2: Jellyfin Movies sync -- the truth feed.

Jellyfin wins library existence/metadata/path/streams. Items that
vanish are tombstoned (missing_since), never deleted. Dry-run reports
create/update/tombstone/ambiguous counts without writing. A second
consecutive real run must report zero changes (idempotence).
"""

from __future__ import annotations

import json
import sqlite3
import urllib.parse
import urllib.request
from pathlib import Path

from .db import utcnow

# Jellyfin/Radarr/Sonarr see /mnt/jellyfin/Media as /media (step 3.0).
PATH_MAP = [("/media/", "/mnt/jellyfin/Media/")]


def map_path(path: str | None) -> str | None:
    if not path:
        return None
    for src, dst in PATH_MAP:
        if path.startswith(src):
            return dst + path[len(src):]
    return path


class JellyfinClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 15):
        self.base = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _get(self, path: str, params: dict | None = None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            headers={"Authorization": f'MediaBrowser Token="{self.api_key}"'},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def movies_library(self) -> dict:
        folders = self._get("/Library/VirtualFolders")
        for folder in folders:
            if (folder.get("CollectionType") or "").lower() == "movies":
                return {
                    "id": folder.get("ItemId"),
                    "name": folder.get("Name") or "Movies",
                    "locations": folder.get("Locations") or [],
                }
        raise SystemExit("no Jellyfin library with CollectionType=movies")

    def fetch_movies(self, library_id: str) -> list[dict]:
        items: list[dict] = []
        start = 0
        page = 500
        while True:
            data = self._get(
                "/Items",
                {
                    "ParentId": library_id,
                    "IncludeItemTypes": "Movie",
                    "Recursive": "true",
                    "CollapseBoxSetItems": "false",
                    "Fields": "ProviderIds,Path,MediaStreams,DateCreated,"
                              "Overview,SortName,OriginalTitle,RunTimeTicks",
                    "StartIndex": start,
                    "Limit": page,
                },
            )
            batch = data.get("Items") or []
            items.extend(batch)
            total = data.get("TotalRecordCount", len(items))
            start += len(batch)
            if not batch or start >= total:
                return items

    def _post(self, path: str, params: dict | None = None) -> int:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            headers={"Authorization": f'MediaBrowser Token="{self.api_key}"'},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            resp.read()
            return int(resp.status)

    def trigger_library_scan(self) -> int:
        """Ask Jellyfin to rescan libraries (async on Jellyfin's side).

        Write-through hook for rip finalize / transcode swap: trigger
        the scan, then a later sync cycle picks the change up.
        """
        return self._post("/Library/Refresh")

    def _post_json(self, path: str, params: dict, body: dict) -> int:
        url = self.base + path + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f'MediaBrowser Token="{self.api_key}"',
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            resp.read()
            return int(resp.status)

    def virtual_folders(self) -> list[dict]:
        return self._get("/Library/VirtualFolders") or []

    def kids_tv_library(self, location: str = "/media/Kids TV"):
        """The Kids TV folder dict, or None if not created yet."""
        for folder in self.virtual_folders():
            locations = folder.get("Locations") or []
            if location in locations or \
                    (folder.get("Name") or "") == "Kids TV":
                return folder
        return None

    def ensure_kids_tv_library(
            self, location: str = "/media/Kids TV") -> dict:
        """Create the Kids TV library if missing; return its state.

        Shows-type so seasons/episodes/continue-watching work, but
        every remote metadata/image fetcher is explicitly empty for
        Series/Season/Episode/Video and internet providers are off:
        auto-assigned episode numbers must never pull wrong TMDB
        episode descriptions. Local NFOs and thumbnails (written by
        downloads.py) are the metadata. A type with no TypeOptions
        entry falls back to server defaults, hence all four entries.
        """
        existing = self.kids_tv_library(location)
        if existing:
            return {"exists": True, "created": False,
                    "name": existing.get("Name"),
                    "locations": existing.get("Locations") or []}
        options = {
            "Enabled": True,
            "EnableRealtimeMonitor": True,
            "EnableInternetProviders": False,
            "SaveLocalMetadata": False,
            "MetadataSavers": [],
            "SubtitleDownloadLanguages": [],
            "TypeOptions": [
                {"Type": kind, "MetadataFetchers": [],
                 "MetadataFetcherOrder": [], "ImageFetchers": [],
                 "ImageFetcherOrder": []}
                for kind in ("Series", "Season", "Episode", "Video")
            ],
        }
        self._post_json(
            "/Library/VirtualFolders",
            {"name": "Kids TV", "collectionType": "tvshows",
             "paths": location, "refreshLibrary": "true"},
            options)
        created = self.kids_tv_library(location)
        return {"exists": bool(created), "created": True,
                "name": (created or {}).get("Name") or "Kids TV",
                "locations": (created or {}).get("Locations")
                or [location]}

    def list_api_keys(self) -> list[dict]:
        data = self._get("/Auth/Keys")
        return data.get("Items") or []

    def create_api_key(self, app_name: str) -> int:
        return self._post("/Auth/Keys", {"App": app_name})

    def fetch_poster(self, jellyfin_id: str, max_width: int = 400) -> bytes:
        url = (
            f"{self.base}/Items/{jellyfin_id}/Images/Primary"
            f"?maxWidth={max_width}"
        )
        req = urllib.request.Request(
            url,
            headers={"Authorization": f'MediaBrowser Token="{self.api_key}"'},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read()


def _provider_ids(item: dict) -> tuple[int | None, str | None]:
    providers = item.get("ProviderIds") or {}
    tmdb = None
    for key in ("Tmdb", "TMDB", "tmdb"):
        if providers.get(key):
            try:
                tmdb = int(str(providers[key]).strip())
            except ValueError:
                tmdb = None
            break
    imdb = providers.get("Imdb") or providers.get("IMDB") or providers.get("imdb")
    return tmdb, imdb


def _title_fields(item: dict) -> dict:
    tmdb, imdb = _provider_ids(item)
    ticks = item.get("RunTimeTicks")
    image_tags = item.get("ImageTags") or {}
    return {
        "title": item.get("Name") or "(untitled)",
        "original_title": item.get("OriginalTitle"),
        "sort_title": item.get("SortName"),
        "year": item.get("ProductionYear"),
        "tmdb_id": tmdb,
        "imdb_id": imdb,
        "overview": item.get("Overview"),
        "runtime_minutes": round(ticks / 600_000_000) if ticks else None,
        "poster_path": (
            f"jellyfin:{item['Id']}:{image_tags.get('Primary')}"
            if image_tags.get("Primary") else None
        ),
        "backdrop_path": None,
    }


def sync_movies(
    con: sqlite3.Connection,
    items: list[dict],
    library: dict,
    dry_run: bool = False,
) -> dict:
    """Upsert Jellyfin movie items; tombstone vanished ones.

    Returns counts: fetched, created_titles, updated_titles,
    created_items, updated_items, tombstoned, revived, ambiguous,
    duplicate_tmdb (list of tmdb ids with >1 Jellyfin item).
    """
    now = utcnow()
    counts = {
        "fetched": len(items), "created_titles": 0, "updated_titles": 0,
        "created_items": 0, "updated_items": 0, "tombstoned": 0,
        "revived": 0, "ambiguous": 0, "duplicate_tmdb": [],
    }
    # Jellyfin returns collection/boxset entries (path under
    # /config/data/collections) inside the Movies query; they are
    # not playable movies and must not count as library truth.
    locations = library.get("locations") or []
    if locations:
        items = [
            item for item in items
            if any((item.get("Path") or "").startswith(loc.rstrip("/") + "/")
                   for loc in locations)
        ]
        counts["fetched"] = len(items)
    seen_ids: set[str] = set()
    tmdb_seen: dict[int, int] = {}

    def work():
        for item in items:
            jellyfin_id = item["Id"]
            seen_ids.add(jellyfin_id)
            fields = _title_fields(item)
            repeat_tmdb = False
            if fields["tmdb_id"]:
                repeat_tmdb = fields["tmdb_id"] in tmdb_seen
                tmdb_seen[fields["tmdb_id"]] = tmdb_seen.get(fields["tmdb_id"], 0) + 1

            existing_item = con.execute(
                "SELECT * FROM jellyfin_items WHERE jellyfin_id=?",
                (jellyfin_id,),
            ).fetchone()

            # Resolve title: existing item link, then TMDB id, else new.
            title_id = existing_item["title_id"] if existing_item else None
            if title_id is None and fields["tmdb_id"]:
                row = con.execute(
                    "SELECT id FROM titles WHERE kind='movie' AND tmdb_id=?",
                    (fields["tmdb_id"],),
                ).fetchone()
                title_id = row[0] if row else None

            if title_id is None:
                # Same title+year without TMDB evidence: report, and
                # still create a separate title (never auto-merge).
                clash = con.execute(
                    "SELECT COUNT(*) FROM titles WHERE kind='movie'"
                    " AND lower(title)=lower(?) AND year IS ?",
                    (fields["title"], fields["year"]),
                ).fetchone()[0]
                if clash:
                    counts["ambiguous"] += 1
                cur = con.execute(
                    "INSERT INTO titles (kind, title, original_title,"
                    " sort_title, year, tmdb_id, imdb_id, overview,"
                    " runtime_minutes, poster_path, backdrop_path,"
                    " metadata_source, confidence, created_at, updated_at)"
                    " VALUES ('movie', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                    " 'jellyfin', 'high', ?, ?)",
                    (
                        fields["title"], fields["original_title"],
                        fields["sort_title"], fields["year"],
                        fields["tmdb_id"], fields["imdb_id"],
                        fields["overview"], fields["runtime_minutes"],
                        fields["poster_path"], fields["backdrop_path"],
                        now, now,
                    ),
                )
                title_id = cur.lastrowid
                counts["created_titles"] += 1
            else:
                current = con.execute(
                    "SELECT * FROM titles WHERE id=?", (title_id,)
                ).fetchone()
                # Duplicate-TMDB versions must not flip title fields
                # back and forth between runs (idempotence).
                changed = not repeat_tmdb and any(
                    current[key] != fields[key]
                    for key in fields
                    if fields[key] is not None
                )
                if changed:
                    con.execute(
                        "UPDATE titles SET title=?, original_title=?,"
                        " sort_title=?, year=?, tmdb_id=COALESCE(?, tmdb_id),"
                        " imdb_id=COALESCE(?, imdb_id),"
                        " overview=COALESCE(?, overview),"
                        " runtime_minutes=COALESCE(?, runtime_minutes),"
                        " poster_path=COALESCE(?, poster_path),"
                        " metadata_source='jellyfin', updated_at=?"
                        " WHERE id=?",
                        (
                            fields["title"], fields["original_title"],
                            fields["sort_title"], fields["year"],
                            fields["tmdb_id"], fields["imdb_id"],
                            fields["overview"], fields["runtime_minutes"],
                            fields["poster_path"], now, title_id,
                        ),
                    )
                    counts["updated_titles"] += 1

            path_jf = item.get("Path")
            values = (
                title_id, library.get("id"), library.get("name"),
                path_jf, map_path(path_jf), item.get("DateCreated"),
                json.dumps(item.get("MediaStreams") or []),
                json.dumps(item),
            )
            if existing_item is None:
                con.execute(
                    "INSERT INTO jellyfin_items (title_id, jellyfin_id,"
                    " library_id, library_name, path_jellyfin, path_local,"
                    " media_type, date_added, last_seen_at, missing_since,"
                    " streams_json, raw_json, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'movie', ?, ?, NULL, ?, ?, ?)",
                    (values[0], jellyfin_id, values[1], values[2],
                     values[3], values[4], values[5], now,
                     values[6], values[7], now),
                )
                counts["created_items"] += 1
            else:
                was_missing = existing_item["missing_since"] is not None
                changed = (
                    existing_item["title_id"] != title_id
                    or existing_item["path_jellyfin"] != path_jf
                    or existing_item["streams_json"] != values[6]
                    or was_missing
                )
                con.execute(
                    "UPDATE jellyfin_items SET title_id=?, library_id=?,"
                    " library_name=?, path_jellyfin=?, path_local=?,"
                    " date_added=?, last_seen_at=?, missing_since=NULL,"
                    " streams_json=?, raw_json=?, updated_at=?"
                    " WHERE jellyfin_id=?",
                    (*values[:6], now, values[6], values[7], now,
                     jellyfin_id),
                )
                if was_missing:
                    counts["revived"] += 1
                elif changed:
                    counts["updated_items"] += 1

        # Tombstone items Jellyfin no longer lists.
        rows = con.execute(
            "SELECT jellyfin_id FROM jellyfin_items"
            " WHERE media_type='movie' AND missing_since IS NULL"
        ).fetchall()
        for (jellyfin_id,) in rows:
            if jellyfin_id not in seen_ids:
                con.execute(
                    "UPDATE jellyfin_items SET missing_since=?, updated_at=?"
                    " WHERE jellyfin_id=?",
                    (now, now, jellyfin_id),
                )
                counts["tombstoned"] += 1

    if dry_run:
        con.execute("SAVEPOINT jellyfin_sync_dry")
        try:
            work()
        finally:
            con.execute("ROLLBACK TO jellyfin_sync_dry")
            con.execute("RELEASE jellyfin_sync_dry")
    else:
        run_id = con.execute(
            "INSERT INTO sync_runs (source, started_at, status)"
            " VALUES ('jellyfin', ?, 'running')",
            (now,),
        ).lastrowid
        con.commit()
        try:
            with con:
                work()
        except Exception as exc:
            con.execute(
                "UPDATE sync_runs SET finished_at=?, status='error',"
                " error=? WHERE id=?",
                (utcnow(), str(exc)[:500], run_id),
            )
            con.commit()
            raise
        counts["duplicate_tmdb"] = sorted(
            t for t, n in tmdb_seen.items() if n > 1
        )
        con.execute(
            "UPDATE sync_runs SET finished_at=?, status='ok',"
            " counts_json=? WHERE id=?",
            (utcnow(), json.dumps(counts), run_id),
        )
        con.commit()
        return counts

    counts["duplicate_tmdb"] = sorted(
        t for t, n in tmdb_seen.items() if n > 1
    )
    return counts


def cache_poster(
    client: JellyfinClient, jellyfin_id: str, cache_dir: Path
) -> Path:
    """Fetch and cache a poster; dashboard serves the file, key stays
    server-side. Returns the cached path (existing file is reused)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"{jellyfin_id}.jpg"
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    data = client.fetch_poster(jellyfin_id)
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest
