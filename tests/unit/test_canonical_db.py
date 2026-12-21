"""Phase 3 step 3.1: canonical DB schema/migrations/backup tests."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from canonical.db import (
    backup_db,
    connect,
    current_version,
    integrity_check,
    migrate,
    open_canonical,
    table_counts,
    utcnow,
)
from canonical.schema import LATEST_VERSION

EXPECTED_TABLES = {
    "schema_migrations", "sync_runs", "titles", "jellyfin_items",
    "files", "discs", "rips", "review_items", "transcode_jobs",
    "owned_discs", "external_refs", "health_checks", "events",
    "settings", "drives",
    "titles_fts",
}


class CanonicalDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "canonical.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_migrate_creates_schema(self):
        con = connect(self.db_path)
        applied = migrate(con)
        self.assertEqual(applied, [1, 2])
        self.assertEqual(current_version(con), LATEST_VERSION)
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
            )
        }
        self.assertTrue(EXPECTED_TABLES.issubset(tables), tables)
        self.assertEqual(integrity_check(con), "ok")
        con.close()

    def test_migrate_is_idempotent(self):
        con = open_canonical(self.db_path)
        self.assertEqual(migrate(con), [])
        self.assertEqual(migrate(con), [])
        rows = con.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        self.assertEqual(rows, LATEST_VERSION)
        con.close()

    def test_pragmas_wal_and_foreign_keys(self):
        con = open_canonical(self.db_path)
        self.assertEqual(
            con.execute("PRAGMA journal_mode").fetchone()[0], "wal"
        )
        self.assertEqual(
            con.execute("PRAGMA foreign_keys").fetchone()[0], 1
        )
        con.close()

    def test_foreign_keys_enforced(self):
        con = open_canonical(self.db_path)
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO jellyfin_items"
                " (title_id, jellyfin_id, last_seen_at, updated_at)"
                " VALUES (9999, 'jf-x', ?, ?)",
                (utcnow(), utcnow()),
            )
        con.close()

    def test_title_fts_search_and_tombstone(self):
        con = open_canonical(self.db_path)
        now = utcnow()
        cur = con.execute(
            "INSERT INTO titles (kind, title, year, tmdb_id,"
            " metadata_source, created_at, updated_at)"
            " VALUES ('movie', 'The Lion King', 1994, 8587,"
            " 'jellyfin', ?, ?)",
            (now, now),
        )
        title_id = cur.lastrowid
        con.execute(
            "INSERT INTO jellyfin_items"
            " (title_id, jellyfin_id, library_name, path_jellyfin,"
            "  path_local, last_seen_at, updated_at)"
            " VALUES (?, 'jf-lion', 'Movies',"
            "  '/media/Movies/The Lion King (1994)/movie.mkv',"
            "  '/mnt/jellyfin/Media/Movies/The Lion King (1994)/movie.mkv',"
            "  ?, ?)",
            (title_id, now, now),
        )
        con.commit()
        hits = con.execute(
            "SELECT rowid FROM titles_fts WHERE titles_fts MATCH 'lion'"
        ).fetchall()
        self.assertEqual([h[0] for h in hits], [title_id])
        # Tombstone instead of delete: history row survives.
        con.execute(
            "UPDATE jellyfin_items SET missing_since=? WHERE jellyfin_id='jf-lion'",
            (now,),
        )
        con.commit()
        row = con.execute(
            "SELECT missing_since FROM jellyfin_items WHERE jellyfin_id='jf-lion'"
        ).fetchone()
        self.assertEqual(row[0], now)
        con.close()

    def test_unique_tmdb_per_kind_allows_nulls(self):
        con = open_canonical(self.db_path)
        now = utcnow()
        for title in ("Crash", "Crash"):
            con.execute(
                "INSERT INTO titles (kind, title, created_at, updated_at)"
                " VALUES ('movie', ?, ?, ?)",
                (title, now, now),
            )
        con.commit()  # same title, no tmdb_id: allowed, never auto-merged
        con.execute(
            "INSERT INTO titles (kind, title, year, tmdb_id, created_at, updated_at)"
            " VALUES ('movie', 'Crash', 1996, 401, ?, ?)",
            (now, now),
        )
        con.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO titles (kind, title, year, tmdb_id, created_at, updated_at)"
                " VALUES ('movie', 'Crash', 2004, 401, ?, ?)",
                (now, now),
            )
        con.close()

    def test_health_open_row_unique(self):
        con = open_canonical(self.db_path)
        now = utcnow()
        con.execute(
            "INSERT INTO health_checks"
            " (system, check_key, status, summary, first_seen_at, last_seen_at)"
            " VALUES ('radarr', 'health:1', 'warn', 'x', ?, ?)",
            (now, now),
        )
        con.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO health_checks"
                " (system, check_key, status, summary, first_seen_at, last_seen_at)"
                " VALUES ('radarr', 'health:1', 'error', 'y', ?, ?)",
                (now, now),
            )
        con.execute(
            "UPDATE health_checks SET resolved_at=? WHERE check_key='health:1'",
            (now,),
        )
        con.commit()
        # After resolving, a fresh open row for the same check is fine.
        con.execute(
            "INSERT INTO health_checks"
            " (system, check_key, status, summary, first_seen_at, last_seen_at)"
            " VALUES ('radarr', 'health:1', 'warn', 'again', ?, ?)",
            (now, now),
        )
        con.commit()
        con.close()

    def test_backup_roundtrip_and_refuses_overwrite(self):
        con = open_canonical(self.db_path)
        now = utcnow()
        con.execute(
            "INSERT INTO titles (kind, title, created_at, updated_at)"
            " VALUES ('movie', 'Shrek', ?, ?)",
            (now, now),
        )
        con.commit()
        dest = Path(self.tmp.name) / "backup.db"
        report = backup_db(con, dest)
        self.assertEqual(report["integrity_check"], "ok")
        self.assertEqual(report["schema_version"], LATEST_VERSION)
        self.assertEqual(report["counts"]["titles"], 1)
        with self.assertRaises(FileExistsError):
            backup_db(con, dest)
        restored = connect(dest)
        self.assertEqual(table_counts(restored)["titles"], 1)
        restored.close()
        con.close()


if __name__ == "__main__":
    unittest.main()
