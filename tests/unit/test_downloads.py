"""Add Video: YouTube -> Kids TV (Dec 22, 2026).

Pins the decisions: Kids TV destination with auto episode numbers,
720p-default MP4 presets, duplicate-by-video-ID and collision
refusal, staging -> verify -> atomic move with NFO/thumbnail
sidecars, and the page/API wiring with no inline handlers.
yt-dlp itself is faked with a small script; ffprobe is real.
"""

import os
import stat
import tempfile
import unittest
from pathlib import Path

FAKE_YTDLP = '''#!/usr/bin/env python3
import json
import subprocess
import sys

args = sys.argv[1:]
if "--version" in args:
    print("2026.01.01")
    raise SystemExit(0)
if "--dump-single-json" in args:
    print(json.dumps({
        "id": "abc123XYZ_-", "title": "Daniel Tries a New Food",
        "channel": "PBS KIDS", "duration": 2,
        "description": "A test episode.", "upload_date": "20261201",
        "thumbnail": "https://example.invalid/thumb.jpg",
        "formats": [], "subtitles": {}, "automatic_captions": {},
    }))
    raise SystemExit(0)
out = args[args.index("-o") + 1]
dest = out.replace("%(id)s", "abc123XYZ_-").replace("%(ext)s", "mp4")
print("YTDLP_PROGRESS 42.0%|1.0MiB/s|00:03|1000|2000", flush=True)
subprocess.run(
    ["ffmpeg", "-y", "-v", "error",
     "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10",
     "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
     "-c:v", "libx264", "-c:a", "aac", "-shortest", dest],
    check=True)
Path = __import__("pathlib").Path
Path(dest).with_suffix(".jpg").write_bytes(b"\\xff\\xd8fake-jpeg")
print("[Merger] Merging formats into mp4", flush=True)
'''


class DownloadsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.root = base / "Media" / "Kids TV"
        cls.root.mkdir(parents=True)
        cls.db = base / "canonical.db"
        os.environ["CANONICAL_DB_PATH"] = str(cls.db)
        os.environ["KIDS_TV_ROOT"] = str(cls.root)
        os.environ["ENABLE_DOWNLOAD_WORKER"] = "false"
        cls.fake = base / "yt-dlp"
        cls.fake.write_text(FAKE_YTDLP)
        cls.fake.chmod(cls.fake.stat().st_mode | stat.S_IEXEC)
        os.environ["YT_DLP_BIN"] = str(cls.fake)
        from canonical.db import open_canonical
        open_canonical(cls.db).close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def con(self):
        from canonical.db import open_canonical
        return open_canonical(self.db)

    # ---------------------------------------------------------- pure
    def test_parse_youtube_url(self):
        from canonical.downloads import DownloadError, parse_youtube_url
        self.assertEqual(
            parse_youtube_url(
                "https://www.youtube.com/watch?v=abc123XYZ_-&list=PLx"),
            ("abc123XYZ_-",
             "https://www.youtube.com/watch?v=abc123XYZ_-"))
        self.assertEqual(
            parse_youtube_url("youtu.be/abc123XYZ_-?t=9")[0],
            "abc123XYZ_-")
        with self.assertRaises(DownloadError):
            parse_youtube_url("https://vimeo.com/12345")
        with self.assertRaises(DownloadError):
            parse_youtube_url(
                "https://www.youtube.com/playlist?list=PLx")

    def test_suggest_show_from_pbs_kids_title(self):
        from canonical.downloads import suggest_show_and_title
        show, title = suggest_show_and_title({
            "channel": "PBS KIDS",
            "title": "Daniel Tiger's Neighborhood | Daniel Tries "
                     "a New Food | PBS KIDS"})
        self.assertEqual(show, "Daniel Tiger's Neighborhood")
        self.assertEqual(title, "Daniel Tries a New Food")
        show, title = suggest_show_and_title({
            "channel": "Wild Kratts",
            "title": "Wild Kratts - Creature Power | PBS KIDS"})
        self.assertEqual((show, title),
                         ("Wild Kratts", "Creature Power"))

    def test_quality_presets_are_mp4_h264_first(self):
        from canonical.downloads import format_selector
        selector = format_selector("720")
        self.assertIn("height<=720", selector)
        self.assertIn("vcodec^=avc1", selector)
        self.assertIn("acodec^=mp4a", selector)
        self.assertTrue(selector.index("avc1")
                        < selector.index("bv*[height<=720]+ba"))

    def test_estimate_sizes(self):
        from canonical.downloads import estimate_sizes
        info = {"duration": 100, "formats": [
            {"vcodec": "avc1.640028", "acodec": "none", "height": 720,
             "filesize": 50_000_000},
            {"vcodec": "avc1.640028", "acodec": "none", "height": 1080,
             "filesize": 90_000_000},
            {"vcodec": "vp9", "acodec": "none", "height": 1080,
             "filesize": 40_000_000},
            {"vcodec": "none", "acodec": "mp4a.40.2",
             "filesize": 5_000_000},
        ]}
        sizes = estimate_sizes(info)
        self.assertEqual(sizes["720"], 55_000_000)
        self.assertEqual(sizes["1080"], 95_000_000)
        self.assertIsNone(sizes["480"])  # no <=480p H.264 format

    # ------------------------------------------------------------ DB
    def test_enqueue_duplicate_and_collision_refused(self):
        from canonical.downloads import (DownloadError, enqueue,
                                         next_episode)
        con = self.con()
        try:
            job = enqueue(con, self.root, {
                "url": "https://youtu.be/dupVideo123",
                "show": "Wild Kratts", "season": 1, "episode": 1,
                "title": "Creature Power", "quality": "720"})
            self.assertEqual(job["status"], "queued")
            self.assertTrue(job["output_path"].endswith(
                "Wild Kratts/Season 01/Wild Kratts - S01E01 - "
                "Creature Power.mp4"))
            with self.assertRaises(DownloadError):
                enqueue(con, self.root, {
                    "url": "https://youtu.be/dupVideo123",
                    "show": "Wild Kratts", "season": 1, "episode": 2,
                    "title": "Again", "quality": "720"})
            self.assertEqual(
                next_episode(self.root, con, "Wild Kratts", 1), 2)
            # Cancel frees the episode slot and allows retry.
            from canonical.downloads import DownloadManager
            manager = DownloadManager(db_path=self.db, root=self.root)
            cancelled = manager.cancel(job["id"])
            self.assertEqual(cancelled["status"], "cancelled")
            retried = manager.retry(job["id"])
            self.assertEqual(retried["status"], "queued")
            manager.cancel(job["id"])
        finally:
            con.close()

    def test_next_episode_scans_folder(self):
        from canonical.downloads import next_episode
        season = self.root / "Odd Squad" / "Season 00"
        season.mkdir(parents=True)
        (season / "Odd Squad - S00E03 - Special.mp4").write_bytes(b"x")
        con = self.con()
        try:
            self.assertEqual(
                next_episode(self.root, con, "Odd Squad", 0), 4)
            self.assertEqual(
                next_episode(self.root, con, "Odd Squad", 1), 1)
        finally:
            con.close()

    # -------------------------------------------------------- worker
    def test_run_job_lands_in_kids_tv_with_sidecars(self):
        from canonical.downloads import (DownloadManager, enqueue,
                                         get_job)
        # Drain anything an earlier test queued (the web test's
        # manager thread may still be finishing its fake download).
        import time as _time
        for _ in range(50):
            con = self.con()
            try:
                active = con.execute(
                    "SELECT COUNT(*) FROM download_jobs WHERE status IN"
                    " ('downloading','processing')").fetchone()[0]
                con.execute(
                    "UPDATE download_jobs SET status='cancelled'"
                    " WHERE status='queued'")
                con.commit()
            finally:
                con.close()
            if not active:
                break
            _time.sleep(0.1)
        con = self.con()
        try:
            job = enqueue(con, self.root, {
                "url": "https://www.youtube.com/watch?v=abc123XYZ_-",
                "show": "Daniel Tiger's Neighborhood", "season": 1,
                "episode": 1, "title": "Daniel Tries a New Food",
                "quality": "720"})
        finally:
            con.close()
        hooks = []
        manager = DownloadManager(
            db_path=self.db, root=self.root, binary=str(self.fake),
            jellyfin_hook=lambda: hooks.append("scan") or
            "in Kids TV -- Jellyfin scan triggered",
            notify_hook=lambda msg: hooks.append(msg))
        claimed = manager._claim_next()
        self.assertEqual(claimed["id"], job["id"])
        manager.run_job(claimed)
        con = self.con()
        try:
            done = get_job(con, job["id"])
        finally:
            con.close()
        self.assertEqual(done["status"], "done", done["error"])
        self.assertEqual(done["progress"], 100)
        dest = Path(done["output_path"])
        self.assertTrue(dest.is_file())
        self.assertTrue(dest.with_suffix(".nfo").is_file())
        nfo = dest.with_suffix(".nfo").read_text()
        self.assertIn("Daniel Tries a New Food", nfo)
        self.assertIn('uniqueid type="youtube"', nfo)
        self.assertIn("2026-12-01", nfo)
        self.assertTrue(
            dest.with_name(dest.stem + "-thumb.jpg").is_file())
        self.assertTrue((dest.parent.parent / "tvshow.nfo").is_file())
        self.assertTrue((dest.parent.parent / "poster.jpg").is_file())
        self.assertIn("scan", hooks)
        staging = self.root.parent / ".incoming" / "youtube" \
            / str(job["id"])
        self.assertFalse(staging.exists())

    # ----------------------------------------------------------- web
    def test_add_video_page_and_apis(self):
        import canonical.downloads as downloads
        real_fetch = downloads.fetch_info

        def fake_fetch(url, **kwargs):
            return {
                "_video_id": "previewVid1",
                "_clean_url":
                    "https://www.youtube.com/watch?v=previewVid1",
                "title": "Nature Cat | The Trail | PBS KIDS",
                "channel": "PBS KIDS", "duration": 1500,
                "thumbnail": "https://example.invalid/t.jpg",
                "upload_date": "20261201", "formats": [],
                "subtitles": {"en": []}, "automatic_captions": {},
            }
        downloads.fetch_info = fake_fetch
        try:
            from flask import Flask
            from canonical.web import register_canonical
            app = Flask(__name__)
            register_canonical(app)
            client = app.test_client()
            page = client.get("/add-video")
            self.assertEqual(page.status_code, 200)
            body = page.get_data(as_text=True)
            self.assertIn("Add Video", body)
            self.assertIn("av-url", body)
            self.assertNotIn("onclick=", body)
            preview = client.post(
                "/api/downloads/preview",
                json={"url": "https://youtu.be/previewVid1"})
            self.assertEqual(preview.status_code, 200)
            data = preview.get_json()
            self.assertEqual(data["show"], "Nature Cat")
            self.assertEqual(data["episode_title"], "The Trail")
            self.assertEqual(data["default_quality"], "720")
            self.assertEqual(data["subtitles"], "manual")
            created = client.post("/api/downloads", json={
                "url": data["url"], "video_id": data["video_id"],
                "show": data["show"], "season": 1,
                "episode": data["episode"],
                "title": data["episode_title"], "quality": "720"})
            self.assertEqual(created.status_code, 201)
            listing = client.get("/api/downloads").get_json()
            self.assertTrue(any(
                j["video_id"] == "previewVid1"
                for j in listing["jobs"]))
            self.assertEqual(listing["ytdlp_version"], "2026.01.01")
            # Duplicate through the API is a plain 400, not a 500.
            again = client.post("/api/downloads", json={
                "url": data["url"], "show": "Nature Cat", "season": 1,
                "episode": 99, "title": "Copy", "quality": "720"})
            self.assertEqual(again.status_code, 400)
            self.assertIn("Already have", again.get_json()["error"])
        finally:
            downloads.fetch_info = real_fetch


if __name__ == "__main__":
    unittest.main()
