"""Canonical DB schema (Phase 3 step 3.1).

One SQLite database is the single read source for dashboard, lookup,
review, queue and history. Conflict rules (docs/PHASE3.md):
Jellyfin wins library existence/metadata/path/streams; the app DB wins
disc provenance, review state, transcode state and owned-disc state;
Jellyseerr wins requests; Radarr/Sonarr win monitored/download state;
TMDB only fills gaps. Every imported row carries source + timestamps,
and rows that vanish from their source are tombstoned
(missing_since / resolved_at), never deleted, so history survives.

Migrations are append-only: never edit a shipped migration, add the
next version. Each migration runs in its own transaction.
"""

MIGRATION_1 = """
CREATE TABLE sync_runs (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL,            -- jellyfin|jellyseerr|radarr|sonarr|backfill|tmdb
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running',  -- running|ok|error
    counts_json TEXT NOT NULL DEFAULT '{}',
    error       TEXT
);

CREATE TABLE titles (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'movie',  -- movie|show|music
    title           TEXT NOT NULL,
    original_title  TEXT,
    sort_title      TEXT,
    year            INTEGER,
    tmdb_id         INTEGER,
    imdb_id         TEXT,
    overview        TEXT,
    runtime_minutes INTEGER,
    poster_path     TEXT,                 -- provider path, proxied by dashboard
    backdrop_path   TEXT,
    metadata_source TEXT NOT NULL DEFAULT 'unknown',  -- jellyfin|tmdb|disc|manual
    confidence      TEXT NOT NULL DEFAULT 'high',     -- high|medium|low
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE UNIQUE INDEX titles_kind_tmdb
    ON titles(kind, tmdb_id) WHERE tmdb_id IS NOT NULL;
CREATE INDEX titles_title_year ON titles(title, year);

-- What Jellyfin lists in Movies is the library truth the DB syncs to.
CREATE TABLE jellyfin_items (
    id            INTEGER PRIMARY KEY,
    title_id      INTEGER REFERENCES titles(id),
    jellyfin_id   TEXT NOT NULL UNIQUE,
    library_id    TEXT,
    library_name  TEXT,
    path_jellyfin TEXT,                   -- as Jellyfin sees it (/media/...)
    path_local    TEXT,                   -- mapped (/mnt/jellyfin/Media/...)
    media_type    TEXT NOT NULL DEFAULT 'movie',
    date_added    TEXT,
    last_seen_at  TEXT NOT NULL,
    missing_since TEXT,                   -- tombstone, never delete
    streams_json  TEXT NOT NULL DEFAULT '[]',
    raw_json      TEXT NOT NULL DEFAULT '{}',
    updated_at    TEXT NOT NULL
);
CREATE INDEX jellyfin_items_title ON jellyfin_items(title_id);
CREATE INDEX jellyfin_items_missing ON jellyfin_items(missing_since);

CREATE TABLE files (
    id               INTEGER PRIMARY KEY,
    title_id         INTEGER REFERENCES titles(id),
    path             TEXT NOT NULL UNIQUE,
    role             TEXT NOT NULL DEFAULT 'feature',  -- feature|extra|trailer|subtitle|other
    size_bytes       INTEGER,
    duration_seconds REAL,
    container        TEXT,
    video_codec      TEXT,
    width            INTEGER,
    height           INTEGER,
    audio_json       TEXT NOT NULL DEFAULT '[]',
    subtitle_json    TEXT NOT NULL DEFAULT '[]',
    probe_json       TEXT NOT NULL DEFAULT '{}',
    source           TEXT NOT NULL DEFAULT 'unknown',  -- station|jellyfin|scan|rip
    confidence       TEXT NOT NULL DEFAULT 'high',
    first_seen_at    TEXT NOT NULL,
    last_seen_at     TEXT NOT NULL,
    missing_since    TEXT
);
CREATE INDEX files_title ON files(title_id);

CREATE TABLE discs (
    id             INTEGER PRIMARY KEY,
    legacy_disc_id INTEGER UNIQUE,        -- queue DB discs.id
    label          TEXT,
    disc_type      TEXT NOT NULL DEFAULT 'unknown',  -- dvd|bluray|cd|unknown
    fingerprint    TEXT,
    first_seen_at  TEXT,
    last_seen_at   TEXT,
    raw_json       TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE rips (
    id             INTEGER PRIMARY KEY,
    disc_id        INTEGER REFERENCES discs(id),
    title_id       INTEGER REFERENCES titles(id),
    legacy_rip_id  INTEGER UNIQUE,        -- queue DB rips.id
    status         TEXT NOT NULL DEFAULT 'unknown',
    started_at     TEXT,
    finished_at    TEXT,
    output_path    TEXT,
    worker         TEXT,
    drive_identity TEXT,
    error          TEXT,
    raw_json       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX rips_disc ON rips(disc_id);
CREATE INDEX rips_title ON rips(title_id);

CREATE TABLE review_items (
    id         INTEGER PRIMARY KEY,
    title_id   INTEGER REFERENCES titles(id),
    rip_id     INTEGER REFERENCES rips(id),
    state      TEXT NOT NULL DEFAULT 'pending',  -- pending|approved|rejected|partial
    path       TEXT UNIQUE,
    decided_at TEXT,
    decided_by TEXT,
    notes      TEXT,
    raw_json   TEXT NOT NULL DEFAULT '{}'
);

-- Mirror of station.db jobs until the station writes here directly.
CREATE TABLE transcode_jobs (
    id             INTEGER PRIMARY KEY,
    file_id        INTEGER REFERENCES files(id),
    station_job_id INTEGER UNIQUE,
    profile        TEXT,
    job_class      TEXT,                  -- bluray_feature|dvd_feature|bluray_extra|dvd_extra
    status         TEXT NOT NULL DEFAULT 'queued',
    input_path     TEXT,
    output_path    TEXT,
    input_bytes    INTEGER,
    output_bytes   INTEGER,
    started_at     TEXT,
    finished_at    TEXT,
    peak_temp_c    REAL,
    error          TEXT,
    raw_json       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX transcode_jobs_file ON transcode_jobs(file_id);
CREATE INDEX transcode_jobs_status ON transcode_jobs(status);

CREATE TABLE owned_discs (
    id         INTEGER PRIMARY KEY,
    title_id   INTEGER REFERENCES titles(id),
    title_text TEXT NOT NULL,
    year       INTEGER,
    format     TEXT,                      -- dvd|bluray|cd|unknown
    state      TEXT NOT NULL DEFAULT 'unknown',  -- keep|sell|unknown
    location   TEXT,
    source     TEXT NOT NULL DEFAULT 'manual',   -- list name / manual / rip
    confidence TEXT NOT NULL DEFAULT 'medium',
    notes      TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX owned_discs_title ON owned_discs(title_id);

-- Jellyseerr requests, Radarr/Sonarr monitored state, etc.
CREATE TABLE external_refs (
    id          INTEGER PRIMARY KEY,
    title_id    INTEGER REFERENCES titles(id),
    system      TEXT NOT NULL,            -- jellyseerr|radarr|sonarr|tmdb
    external_id TEXT NOT NULL,
    status      TEXT,
    monitored   INTEGER,                  -- 0|1|NULL
    has_file    INTEGER,                  -- 0|1|NULL
    raw_json    TEXT NOT NULL DEFAULT '{}',
    last_seen_at TEXT NOT NULL,
    UNIQUE(system, external_id)
);
CREATE INDEX external_refs_title ON external_refs(title_id);

-- Health surface: one open row per (system, check_key); resolved rows
-- are kept as history.
CREATE TABLE health_checks (
    id            INTEGER PRIMARY KEY,
    system        TEXT NOT NULL,          -- jellyfin|seerr|radarr|sonarr|ripper|disk|queue
    check_key     TEXT NOT NULL,
    status        TEXT NOT NULL,          -- ok|warn|error|unknown
    summary       TEXT NOT NULL,
    detail        TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    resolved_at   TEXT,
    raw_json      TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX health_checks_open
    ON health_checks(system, check_key) WHERE resolved_at IS NULL;

-- App events only. Full log contents never go in the DB (that is what
-- bloated the old queue DB); logs stay as rotated files.
CREATE TABLE events (
    id       INTEGER PRIMARY KEY,
    ts       TEXT NOT NULL,
    source   TEXT NOT NULL,
    kind     TEXT NOT NULL,
    title_id INTEGER REFERENCES titles(id),
    disc_id  INTEGER REFERENCES discs(id),
    message  TEXT,
    raw_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX events_ts ON events(ts);
CREATE INDEX events_title ON events(title_id);

-- Title search for quick lookup.
CREATE VIRTUAL TABLE titles_fts USING fts5(
    title, original_title,
    content='titles', content_rowid='id'
);
CREATE TRIGGER titles_fts_insert AFTER INSERT ON titles BEGIN
    INSERT INTO titles_fts(rowid, title, original_title)
    VALUES (new.id, new.title, new.original_title);
END;
CREATE TRIGGER titles_fts_delete AFTER DELETE ON titles BEGIN
    INSERT INTO titles_fts(titles_fts, rowid, title, original_title)
    VALUES ('delete', old.id, old.title, old.original_title);
END;
CREATE TRIGGER titles_fts_update AFTER UPDATE ON titles BEGIN
    INSERT INTO titles_fts(titles_fts, rowid, title, original_title)
    VALUES ('delete', old.id, old.title, old.original_title);
    INSERT INTO titles_fts(rowid, title, original_title)
    VALUES (new.id, new.title, new.original_title);
END;
"""

MIGRATION_2 = """
-- Queue DB disc IDs are text; keep them verbatim alongside the int slot.
ALTER TABLE discs ADD COLUMN legacy_disc_key TEXT;
CREATE UNIQUE INDEX discs_legacy_key
    ON discs(legacy_disc_key) WHERE legacy_disc_key IS NOT NULL;

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Registry shape now; drive manager itself is Phase 4.
CREATE TABLE drives (
    id             INTEGER PRIMARY KEY,
    identity       TEXT NOT NULL UNIQUE,  -- stable by-id / serial identity
    label          TEXT,
    device_path    TEXT,
    sg_path        TEXT,
    mapped_worker  TEXT,
    status         TEXT NOT NULL DEFAULT 'unknown',  -- present|missing|unknown
    first_seen_at  TEXT,
    last_seen_at   TEXT,
    raw_json       TEXT NOT NULL DEFAULT '{}'
);
"""

MIGRATION_3 = """
-- Add Video (Dec 22, 2026): YouTube -> Kids TV download queue.
-- The DB is the queue; one background thread claims 'queued' rows.
CREATE TABLE download_jobs (
    id           INTEGER PRIMARY KEY,
    source_url   TEXT NOT NULL,
    video_id     TEXT NOT NULL,
    channel      TEXT,
    show_name    TEXT NOT NULL,
    season       INTEGER NOT NULL DEFAULT 1,
    episode      INTEGER NOT NULL DEFAULT 1,
    title        TEXT NOT NULL,
    quality      TEXT NOT NULL DEFAULT '720',  -- 1080|720|480 preset key
    status       TEXT NOT NULL DEFAULT 'queued',
    -- queued|downloading|processing|done|failed|cancelled
    progress     REAL NOT NULL DEFAULT 0,
    detail       TEXT,
    output_path  TEXT NOT NULL,
    size_bytes   INTEGER,
    error        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT
);
CREATE INDEX download_jobs_status ON download_jobs(status);
CREATE INDEX download_jobs_video ON download_jobs(video_id);
"""

# (version, name, sql) -- append only.
MIGRATIONS = [
    (1, "initial_canonical_schema", MIGRATION_1),
    (2, "settings_drives_legacy_disc_key", MIGRATION_2),
    (3, "download_jobs", MIGRATION_3),
]

LATEST_VERSION = MIGRATIONS[-1][0]
