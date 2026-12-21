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
        for path in ("/overview", "/library", "/lookup", "/transcode",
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

    def test_settings_uses_toggles_and_number_inputs(self):
        body = self.get("/settings")
        self.assertIn("type='checkbox'", body)
        self.assertIn("type='number'", body)


if __name__ == "__main__":
    unittest.main()
