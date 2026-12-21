"""Phase 3 steps 3.2-3.7 backend: sync, backfill, lookup, health."""

import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from canonical import backfill as bf
from canonical.db import open_canonical
from canonical.integrations import alert_decisions, record_health
from canonical.jellyfin import map_path, sync_movies
from canonical.queries import export_list, library, lookup

LIBRARY = {"id": "lib-movies", "name": "Movies",
           "locations": ["/media/Movies"]}


def jf_item(jid, name, year, tmdb=None, path=None):
    item = {
        "Id": jid, "Name": name, "ProductionYear": year,
        "Path": path or f"/media/Movies/{name} ({year})/movie.mkv",
        "DateCreated": "2026-01-01T00:00:00Z",
        "MediaStreams": [{"Type": "Video", "Codec": "hevc"}],
        "ImageTags": {"Primary": "tag1"},
        "ProviderIds": {},
    }
    if tmdb:
        item["ProviderIds"]["Tmdb"] = str(tmdb)
    return item


class SyncBackfillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.con = open_canonical(self.root / "canonical.db")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_map_path(self):
        self.assertEqual(
            map_path("/media/Movies/X/movie.mkv"),
            "/mnt/jellyfin/Media/Movies/X/movie.mkv",
        )
        self.assertEqual(map_path("/other/x"), "/other/x")
        self.assertIsNone(map_path(None))

    def test_jellyfin_sync_dry_run_writes_nothing(self):
        items = [jf_item("a", "Shrek", 2001, 808),
                 jf_item("b", "Crash", 1996, 401)]
        counts = sync_movies(self.con, items, LIBRARY, dry_run=True)
        self.assertEqual(counts["created_items"], 2)
        self.assertEqual(
            self.con.execute("SELECT COUNT(*) FROM titles").fetchone()[0], 0)

    def test_jellyfin_sync_idempotent_and_tombstone(self):
        items = [jf_item("a", "Shrek", 2001, 808),
                 jf_item("b", "Crash", 1996, 401),
                 jf_item("c", "Crash", 2004, 1640)]
        first = sync_movies(self.con, items, LIBRARY)
        self.assertEqual(first["created_items"], 3)
        second = sync_movies(self.con, items, LIBRARY)
        self.assertEqual(second["created_items"], 0)
        self.assertEqual(second["updated_items"], 0)
        self.assertEqual(second["tombstoned"], 0)
        # Crash 1996 and 2004 stay separate titles.
        self.assertEqual(
            self.con.execute(
                "SELECT COUNT(*) FROM titles WHERE title='Crash'"
            ).fetchone()[0], 2)
        # Vanished item tombstones, then revives.
        third = sync_movies(self.con, items[:2], LIBRARY)
        self.assertEqual(third["tombstoned"], 1)
        fourth = sync_movies(self.con, items, LIBRARY)
        self.assertEqual(fourth["revived"], 1)

    def test_duplicate_tmdb_flagged(self):
        items = [jf_item("a", "Shrek", 2001, 808),
                 jf_item("a2", "Shrek", 2001, 808,
                         path="/media/Movies/Shrek (2001)/alt.mkv")]
        counts = sync_movies(self.con, items, LIBRARY)
        self.assertEqual(counts["duplicate_tmdb"], [808])
        again = sync_movies(self.con, items, LIBRARY)
        self.assertEqual(again["updated_titles"], 0)
        self.assertEqual(again["updated_items"], 0)
        self.assertEqual(len(library(self.con, duplicates_only=True)), 2)

    def _station_fixture(self):
        path = self.root / "station.db"
        path.unlink(missing_ok=True)
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, path TEXT,"
            " kind TEXT, cls TEXT, priority INT, status TEXT,"
            " size_bytes INT, mtime REAL, duration REAL, info TEXT,"
            " out_path TEXT, out_size INT, started_at REAL,"
            " finished_at REAL, active_seconds REAL, avg_speed REAL,"
            " progress REAL, speed REAL, fps REAL, peak_temp REAL,"
            " error TEXT, attempts INT, swapped INT, orig_path TEXT)")
        con.execute(
            "INSERT INTO jobs (id, path, kind, cls, priority, status,"
            " size_bytes, duration, info) VALUES (1,"
            " '/mnt/jellyfin/Media/Movies/Shrek (2001)/movie.mkv',"
            " 'feature', 'dvd', 1, 'queued', 1000, 5400, ?)",
            (json.dumps({"video_codec": "mpeg2", "width": 720,
                         "height": 480}),),
        )
        con.execute(
            "INSERT INTO jobs (id, path, kind, cls, priority, status)"
            " VALUES (2, '/mnt/jellyfin/Media/Movies/Ghost/extra.mkv',"
            " 'extra', 'dvd', 2, 'done')")
        con.commit()
        con.close()
        return path

    def _queue_fixture(self):
        path = self.root / "queue.db"
        path.unlink(missing_ok=True)
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE discs (id TEXT PRIMARY KEY, device_path TEXT,"
            " label TEXT, status TEXT, metadata_json TEXT,"
            " created_at TEXT, updated_at TEXT)")
        con.execute(
            "CREATE TABLE rips (id INTEGER PRIMARY KEY, disc_id TEXT,"
            " status TEXT, output_dir TEXT, started_at TEXT,"
            " completed_at TEXT, metadata_json TEXT, created_at TEXT)")
        con.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY,"
            " entity_type TEXT, entity_id TEXT, event_type TEXT,"
            " message TEXT, metadata_json TEXT, created_at TEXT)")
        con.execute(
            "INSERT INTO discs VALUES ('disc-1', '/dev/sr0', 'SHREK_DVD',"
            " 'ripped', '{}', '2026-01-01', '2026-01-02')")
        con.execute(
            "INSERT INTO rips VALUES (1, 'disc-1', 'complete',"
            " '/out/shrek', '2026-01-01', '2026-01-01',"
            " '{\"tmdb_id\": 808}', '2026-01-01')")
        con.execute(
            "INSERT INTO events VALUES (1, 'rip', '1', 'done', 'x',"
            " '{}', '2026-01-01')")
        con.commit()
        con.close()
        return path

    def test_backfill_and_reconcile_and_lookup(self):
        sync_movies(self.con, [jf_item("a", "Shrek", 2001, 808)], LIBRARY)
        with self.con:
            station = bf.backfill_station(self.con, self._station_fixture())
            queue = bf.backfill_queue(self.con, self._queue_fixture())
        self.assertEqual(station["jobs"], 2)
        self.assertEqual(station["linked_to_title"], 1)
        self.assertEqual(station["unlinked"], 1)
        self.assertEqual(queue["discs"], 1)
        self.assertEqual(queue["rips_linked_title"], 1)
        self.assertEqual(queue["events_in_source"], 1)
        # Idempotent re-run.
        with self.con:
            bf.backfill_station(self.con, self._station_fixture())
            bf.backfill_queue(self.con, self._queue_fixture())
        self.assertEqual(
            self.con.execute("SELECT COUNT(*) FROM files").fetchone()[0], 2)
        self.assertEqual(
            self.con.execute("SELECT COUNT(*) FROM rips").fetchone()[0], 1)

        report = bf.reconcile_report(self.con)
        self.assertEqual(report["jellyfin_items_live"], 1)
        self.assertEqual(report["files_unlinked"], 1)
        self.assertEqual(report["transcode_by_status"],
                         {"queued": 1, "done": 1})

        found = lookup(self.con, "shrek")
        self.assertTrue(found["found"])
        self.assertIn("In Jellyfin", found["results"][0]["badges"])
        self.assertIn("Transcoding", found["results"][0]["badges"])
        missing = lookup(self.con, "definitely not a movie xyz")
        self.assertFalse(missing["found"])

        rows = library(self.con)
        self.assertEqual(export_list(rows, "plain"), "Shrek (2001)\n")
        self.assertIn("title,year", export_list(rows, "csv"))
        self.assertEqual(
            json.loads(export_list(rows, "json"))[0]["tmdb_id"], 808)

    def test_owned_csv_and_review_folders(self):
        sync_movies(self.con, [jf_item("a", "Shrek", 2001, 808)], LIBRARY)
        csv_path = self.root / "owned.csv"
        with open(csv_path, "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["title", "year", "format", "state"])
            writer.writerow(["Shrek", "2001", "dvd", "keep"])
            writer.writerow(["Unknown Flick", "1999", "dvd", "sell"])
        review_root = self.root / "pending_review"
        (review_root / "item1").mkdir(parents=True)
        with self.con:
            owned = bf.backfill_owned_csv(
                self.con, csv_path, "test-list")
            review = bf.backfill_review_folders(
                self.con, [review_root, self.root / "absent"])
        self.assertEqual(owned["inserted"], 2)
        self.assertEqual(owned["linked_title"], 1)
        self.assertEqual(review["items"], 1)
        badges = lookup(self.con, "shrek")["results"][0]["badges"]
        self.assertIn("Owned disc", badges)

    def test_health_transitions_and_alerts(self):
        with self.con:
            self.assertEqual(
                record_health(self.con, "radarr", "api", "error", "down"),
                "opened")
            self.assertEqual(
                record_health(self.con, "radarr", "api", "error", "down"),
                "updated")
            self.assertEqual(
                record_health(self.con, "radarr", "api", "ok", "up"),
                "resolved")
            self.assertEqual(
                record_health(self.con, "radarr", "api", "ok", "up"),
                "ok")
        cards = [
            {"system": "radarr", "check": "api", "status": "error",
             "summary": "down", "transition": "opened"},
            {"system": "sonarr", "check": "api", "status": "ok",
             "summary": "up", "transition": "resolved"},
            {"system": "seerr", "check": "api", "status": "error",
             "summary": "down", "transition": "updated"},
        ]
        decisions = alert_decisions(cards, {})
        self.assertEqual(
            [(d["system"], d["alert"]) for d in decisions],
            [("radarr", "opened"), ("sonarr", "recovered"),
             ("seerr", "still_failing")],
        )


if __name__ == "__main__":
    unittest.main()
