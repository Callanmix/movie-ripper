"""Dashboard design-system regression tests (Dec 21, 2026).

The old Drives page rendered nothing: its JS had unescaped quotes
in inline onchange/onclick attributes, so the whole script failed
to parse. These tests pin the fixes: no inline handlers anywhere,
drive cards server-rendered with Start/Stop, /drives merged into
/ripper, temperature chart present, every page 200.
"""

import os
import re
import tempfile
import unittest
from pathlib import Path


class DashboardDesignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "canonical.db"
        os.environ["CANONICAL_DB_PATH"] = str(cls.db)
        from canonical.db import open_canonical
        con = open_canonical(cls.db)
        con.execute(
            "INSERT INTO drives (identity, label, device_path, sg_path,"
            " mapped_worker, status, first_seen_at, last_seen_at)"
            " VALUES ('usb-TEST-0:0', 'TEST DRIVE', '/dev/sr9',"
            " '/dev/sg9', 'ripper-1', 'present',"
            " '2026-12-21T00:00:00+00:00', '2026-12-21T00:00:00+00:00')")
        con.commit()
        con.close()
        from flask import Flask
        from canonical.web import register_canonical
        app = Flask(__name__)
        register_canonical(app)
        cls.client = app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def get(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, path)
        return resp.get_data(as_text=True)

    def test_all_pages_render_without_inline_handlers(self):
        for path in ("/overview", "/library", "/lookup", "/add-video",
                     "/transcode",
                     "/ripper", "/health", "/settings", "/styleguide"):
            body = self.get(path)
            self.assertIsNone(
                re.search(r"\son(click|change|submit)=", body),
                f"{path} has an inline event handler")
            self.assertIn("<h1>", body, path)

    def test_ripper_server_renders_drive_cards_with_controls(self):
        body = self.get("/ripper")
        self.assertIn("TEST DRIVE", body)
        self.assertIn("data-rip='start'", body)
        self.assertIn("data-rip='stop'", body)
        self.assertIn("data-rip='restart'", body)
        self.assertIn("data-map='usb-TEST-0:0'", body)

    def test_drives_page_merged_into_ripper(self):
        resp = self.client.get("/drives")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/ripper#drives", resp.headers["Location"])

    def test_temperature_chart_wired(self):
        body = self.get("/transcode")
        self.assertIn("tempChart(d.temps", body)
        self.assertIn("pause", body)
        self.assertIn("tc-worker", body)

    def test_transcode_start_now_up_next_and_skeleton(self):
        body = self.get("/transcode")
        self.assertIn("data-ctl='start_now'", body)
        self.assertIn("tc-upnext", body)
        self.assertIn("skeleton", body)
        self.assertIn("/assets/dashboard.css?v=", body)

    def test_window_override_and_status_up_next(self):
        import copy
        import time as _time
        from station import db as station_db
        from station.config import DEFAULTS
        from station.dashboard import build_status, make_app
        from station.worker import window_override_until
        cfg = copy.deepcopy(DEFAULTS)
        data = Path(self.tmp.name) / "station"
        data.mkdir(exist_ok=True)
        cfg["paths"].update({
            "media_root": str(Path(self.tmp.name) / "Media"),
            "output_root": str(Path(self.tmp.name) / "Media-hevc"),
            "data_dir": str(data)})
        conn = station_db.connect(cfg)
        conn.execute(
            "INSERT INTO jobs (path, kind, cls, priority, status,"
            " size_bytes, duration) VALUES"
            " (?, 'feature', 'bluray', 1, 'queued', 1000, 3600),"
            " (?, 'feature', 'dvd', 2, 'queued', 500, 1800),"
            " (?, 'feature', 'dvd', 2, 'done', 500, 1800)",
            (str(Path(cfg["paths"]["media_root"]) / "Movies" /
                 "A (2020)" / "a.mkv"),
             str(Path(cfg["paths"]["media_root"]) / "Movies" /
                 "B (2020)" / "b.mkv"),
             str(Path(cfg["paths"]["media_root"]) / "Movies" /
                 "C (2020)" / "c.mkv")))
        conn.execute(
            "UPDATE jobs SET out_size=200, active_seconds=60"
            " WHERE status='done'")
        conn.commit()
        (data / "PAUSE").touch()
        status = build_status(cfg)
        self.assertTrue(status["worker"]["paused"])
        self.assertEqual(
            [j["kind"] for j in status["up_next"]],
            ["feature", "feature"])
        self.assertIn("A (2020)", status["up_next"][0]["title"])
        self.assertIsNone(window_override_until(cfg))
        client = make_app(cfg).test_client()
        resp = client.post("/api/control",
                           json={"action": "start_now"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse((data / "PAUSE").exists())
        until = window_override_until(cfg)
        self.assertIsNotNone(until)
        self.assertGreater(until, _time.time() + 11 * 3600)
        resp = client.post("/api/control", json={"action": "pause"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue((data / "PAUSE").exists())
        self.assertIsNone(window_override_until(cfg))

    def test_settings_uses_toggles_and_number_inputs(self):
        body = self.get("/settings")
        self.assertIn("type='checkbox'", body)
        self.assertIn("type='number'", body)


if __name__ == "__main__":
    unittest.main()
