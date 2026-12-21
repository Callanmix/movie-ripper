"""Persisted Phase 3 settings (settings table, schema v2).

Env vars override the DB so compose can force a value; the Settings
page writes the DB. Defaults are the plan's proposed values.
"""

from __future__ import annotations

import os
import sqlite3

from .db import utcnow

DEFAULTS: dict[str, str] = {
    "sync_interval_minutes": "15",
    "stale_after_minutes": "60",
    "alerts_enabled": "true",
    "alert_cooldown_minutes": "360",
    "scan_before_sync": "false",
    "backup_interval_days": "7",
    "alerts_muted": "",  # comma list system:check or system:*
}

ENV_OVERRIDES = {
    "sync_interval_minutes": "CANONICAL_SYNC_INTERVAL_MINUTES",
    "stale_after_minutes": "CANONICAL_STALE_AFTER_MINUTES",
    "alerts_enabled": "CANONICAL_ALERTS_ENABLED",
    "alert_cooldown_minutes": "CANONICAL_ALERT_COOLDOWN_MINUTES",
    "scan_before_sync": "CANONICAL_SCAN_BEFORE_SYNC",
    "backup_interval_days": "CANONICAL_BACKUP_INTERVAL_DAYS",
}


def get_setting(con: sqlite3.Connection, key: str) -> str:
    env_key = ENV_OVERRIDES.get(key)
    if env_key and os.environ.get(env_key):
        return os.environ[env_key]
    row = con.execute(
        "SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row:
        return row[0]
    return DEFAULTS.get(key, "")


def set_setting(con: sqlite3.Connection, key: str, value: str) -> None:
    if key not in DEFAULTS:
        raise ValueError(f"unknown setting: {key}")
    con.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
        " updated_at=excluded.updated_at",
        (key, str(value), utcnow()),
    )


def get_int(con: sqlite3.Connection, key: str, minimum: int = 1) -> int:
    try:
        return max(minimum, int(float(get_setting(con, key))))
    except (TypeError, ValueError):
        return max(minimum, int(DEFAULTS[key]))


def get_bool(con: sqlite3.Connection, key: str) -> bool:
    return get_setting(con, key).strip().lower() in ("1", "true", "yes", "on")


def all_settings(con: sqlite3.Connection) -> dict[str, str]:
    return {key: get_setting(con, key) for key in DEFAULTS}
