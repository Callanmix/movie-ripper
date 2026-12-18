#!/usr/bin/env python3
"""Unit tests for queue_manager.py database operations."""

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import queue_manager  # noqa: E402


def capture_json(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args, **kwargs)
    return json.loads(buf.getvalue().strip())


class BaseQueueTest(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.mktemp(suffix=".db")
        queue_manager.init_db(self.db_file)

    def tearDown(self):
        if os.path.exists(self.db_file):
            os.remove(self.db_file)


class TestQueueManagerInit(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.mktemp(suffix=".db")

    def tearDown(self):
        if os.path.exists(self.db_file):
            os.remove(self.db_file)

    def test_init_db_creates_tables(self):
        queue_manager.init_db(self.db_file)
        conn = sqlite3.connect(self.db_file)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        conn.close()

        expected = {
            "workers",
            "drives",
            "discs",
            "rips",
            "titles",
            "media_items",
            "files",
            "review_items",
            "transcode_jobs",
            "events",
            "jobs",
        }
        self.assertTrue(expected.issubset(tables))

    def test_init_db_idempotent(self):
        queue_manager.init_db(self.db_file)
        queue_manager.init_db(self.db_file)
        self.assertTrue(os.path.exists(self.db_file))


class TestWorkerManagement(BaseQueueTest):
    def test_register_worker_creates_entry(self):
        parsed = capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
            hostname="localhost",
        )
        self.assertEqual(parsed["worker_id"], "worker-1")
        self.assertEqual(parsed["status"], "idle")

    def test_register_worker_updates_existing(self):
        capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
        )
        capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr1",
        )
        workers = capture_json(queue_manager.list_workers, self.db_file)
        self.assertEqual(len(workers), 1)
        self.assertEqual(workers[0]["device_path"], "/dev/sr1")

    def test_worker_heartbeat_updates_status(self):
        capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
        )
        parsed = capture_json(queue_manager.heartbeat, self.db_file, worker_id="worker-1")
        self.assertEqual(parsed["worker_id"], "worker-1")
        self.assertIn("heartbeat", parsed)


class TestDriveAndDiscManagement(BaseQueueTest):
    def test_register_worker_creates_drive_and_lists(self):
        capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
        )
        drives = capture_json(queue_manager.list_drives, self.db_file)
        self.assertEqual(len(drives), 1)
        self.assertEqual(drives[0]["device_path"], "/dev/sr0")

    def test_upsert_disc_with_metadata(self):
        parsed = capture_json(
            queue_manager.upsert_disc,
            self.db_file,
            disc_id="disc-1",
            label="Movie Disc",
            device_path="/dev/sr0",
            metadata=json.dumps({"format": "BD", "region": "A"}),
        )
        self.assertEqual(parsed["id"], "disc-1")


class TestRipAndJobLifecycle(BaseQueueTest):
    def test_create_rip_and_enqueue_job(self):
        capture_json(
            queue_manager.register_worker,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
        )
        capture_json(
            queue_manager.upsert_disc,
            self.db_file,
            disc_id="disc-1",
            label="Test Disc",
            device_path="/dev/sr0",
        )
        rip = capture_json(
            queue_manager.create_rip,
            self.db_file,
            disc_id="disc-1",
            status="queued",
        )
        self.assertEqual(rip["status"], "queued")

        job = capture_json(
            queue_manager.enqueue_job,
            self.db_file,
            disc_id="disc-1",
            device_path="/dev/sr0",
            priority=100,
        )
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["disc_id"], "disc-1")

        claimed_id = capture_json(
            queue_manager.claim_job,
            self.db_file,
            worker_id="worker-1",
            device_path="/dev/sr0",
        )
        self.assertEqual(claimed_id, job["id"])

        completed = capture_json(
            queue_manager.complete_job,
            self.db_file,
            job_id=job["id"],
        )
        self.assertEqual(completed["status"], "complete")


class TestEventsAndSerialization(BaseQueueTest):
    def test_record_and_list_events(self):
        parsed = capture_json(
            queue_manager.record_event,
            self.db_file,
            entity_type="disc",
            entity_id="disc-1",
            event_type="discovered",
        )
        self.assertEqual(parsed["event_type"], "discovered")
        events = capture_json(queue_manager.list_events, self.db_file)
        self.assertEqual(len(events), 1)

    def test_json_or_empty_with_none(self):
        self.assertEqual(queue_manager._json_or_empty(None), "{}")


if __name__ == "__main__":
    unittest.main()
