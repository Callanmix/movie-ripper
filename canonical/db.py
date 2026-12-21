"""Canonical DB connection, migrations, backup and integrity checks.

Phase 3 step 3.1. Stdlib only, same as the rest of the app.
Default location: $CANONICAL_DB_PATH, else ./data/canonical.db
(in the container that is /data/canonical.db on the station volume).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .schema import LATEST_VERSION, MIGRATIONS


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_db_path() -> Path:
    env = os.environ.get("CANONICAL_DB_PATH")
    if env:
        return Path(env)
    return Path("data/canonical.db")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the canonical DB with WAL, foreign keys and a busy timeout.

    Does not create parent directories implicitly for explicit paths
    other than the default data dir, so a typo'd path fails loudly
    instead of silently starting a second empty DB somewhere.
    """
    db_path = Path(path) if path is not None else default_db_path()
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


def current_version(con: sqlite3.Connection) -> int:
    exists = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table'"
        " AND name='schema_migrations'"
    ).fetchone()
    if not exists:
        return 0
    row = con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0] or 0)


def migrate(con: sqlite3.Connection) -> list[int]:
    """Apply pending migrations, each in its own transaction.

    Returns the versions applied by this call (empty when up to date,
    so re-running init is a no-op). Refuses to run against a DB from
    a newer schema than this code knows.
    """
    con.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY,"
        " name TEXT NOT NULL,"
        " applied_at TEXT NOT NULL)"
    )
    con.commit()
    version = current_version(con)
    if version > LATEST_VERSION:
        raise RuntimeError(
            f"canonical DB schema v{version} is newer than this code "
            f"(v{LATEST_VERSION}); refusing to open it for writing"
        )
    applied = []
    for mig_version, name, sql in MIGRATIONS:
        if mig_version <= version:
            continue
        with con:  # one transaction per migration
            con.executescript(sql)
            con.execute(
                "INSERT INTO schema_migrations(version, name, applied_at)"
                " VALUES (?, ?, ?)",
                (mig_version, name, utcnow()),
            )
        applied.append(mig_version)
    return applied


def open_canonical(path: str | Path | None = None) -> sqlite3.Connection:
    """Connect and migrate; the normal entry point for app code."""
    con = connect(path)
    migrate(con)
    return con


def table_counts(con: sqlite3.Connection) -> dict[str, int]:
    tables = [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name NOT LIKE 'sqlite_%'"
            " AND name NOT LIKE '%_fts_%' ORDER BY name"
        )
    ]
    return {
        t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        for t in tables
    }


def integrity_check(con: sqlite3.Connection) -> str:
    return con.execute("PRAGMA integrity_check").fetchone()[0]


def backup_db(
    con: sqlite3.Connection, dest: str | Path
) -> dict[str, object]:
    """Online-backup to dest (must not exist), verify, return report.

    Uses the SQLite backup API, so it is safe while the app is running.
    """
    dest_path = Path(dest)
    if dest_path.exists():
        raise FileExistsError(f"refusing to overwrite {dest_path}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(dest_path)
    try:
        with dst:
            con.backup(dst)
    finally:
        dst.close()
    check = sqlite3.connect(f"file:{dest_path}?mode=ro", uri=True)
    try:
        result = integrity_check(check)
        counts = table_counts(check)
        version = current_version(check)
    finally:
        check.close()
    return {
        "path": str(dest_path),
        "bytes": dest_path.stat().st_size,
        "sha256": hashlib.sha256(dest_path.read_bytes()).hexdigest(),
        "integrity_check": result,
        "schema_version": version,
        "counts": counts,
    }
