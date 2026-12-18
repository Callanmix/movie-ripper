"""SQLite job queue shared by the worker, dashboard and swap tool."""
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,            -- feature | extra
    cls TEXT NOT NULL,             -- bluray | dvd  (by video height)
    priority INTEGER NOT NULL,
    status TEXT NOT NULL,          -- queued running done no_gain skipped failed
    size_bytes INTEGER,
    mtime REAL,
    duration REAL,
    info TEXT,                     -- ffprobe summary as JSON
    out_path TEXT,
    out_size INTEGER,
    started_at REAL,
    finished_at REAL,
    active_seconds REAL,
    avg_speed REAL,
    progress REAL DEFAULT 0,
    speed REAL,
    fps REAL,
    peak_temp REAL,
    error TEXT,
    attempts INTEGER DEFAULT 0,
    swapped INTEGER DEFAULT 0,
    orig_path TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, priority, path);
CREATE TABLE IF NOT EXISTS temps (ts REAL, temp_c REAL, state TEXT);
CREATE INDEX IF NOT EXISTS temps_ts ON temps(ts);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def connect(cfg):
    data_dir = cfg["paths"]["data_dir"]
    os.makedirs(data_dir, exist_ok=True)
    conn = sqlite3.connect(os.path.join(data_dir, "station.db"), timeout=30,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    return conn


def set_meta(conn, **kv):
    for k, v in kv.items():
        conn.execute("INSERT INTO meta(k, v) VALUES(?, ?) "
                     "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                     (k, "" if v is None else str(v)))


def get_meta(conn):
    return {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM meta")}


def record_temp(conn, temp, state):
    if temp is not None:
        conn.execute("INSERT INTO temps(ts, temp_c, state) VALUES(?, ?, ?)",
                     (time.time(), temp, state))


def update(conn, job_id, **fields):
    cols = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
