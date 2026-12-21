"""Phase 3 finish: workers, scheduler, alerts, settings, owned
import, dedicated Jellyfin key, dashboard wiring.

Run: python3 -m unittest discover -s tests/unit
"""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from canonical import backfill as bf
from canonical.alerts import dispatch_alerts, format_alert
from canonical.db import open_canonical
from canonical.jellyfin_key import ensure_dedicated_key, update_env_value
from canonical.queries import lookup
from canonical.scheduler import run_sync_cycle, scheduler_loop
from canonical.settings import get_bool, get_int, set_setting
from canonical.workers import configured_slots, merge_worker_status, parse_slots

REPO = Path(__file__).resolve().parents[2]


def load_control_service():
    spec = importlib.util.spec_from_file_location(
        "control_service", REPO / "app" / "control-service.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkerSlotsTest(unittest.TestCase):
    def test_default_slots_always_listed(self):
        slots = configured_slots({})
        self.assertEqual([s["worker"] for s in slots],
                         ["ripper-1", "ripper-2"])
        merged = merge_worker_status(slots, [], device_exists=lambda p: True)
        self.assertEqual(len(merged), 2)
        self.assertTrue(all(w["status"] == "stopped" for w in merged))
        self.assertTrue(all(w["startable"] for w in merged))

    def test_parse_slots_rejects_junk(self):
        slots = parse_slots("ripper-1:/dev/sr0,bad,evil:/etc/passwd,"
                            "ripper-1:/dev/sr9,ok-2:/dev/sr2")
        self.assertEqual([(s["worker"], s["device"]) for s in slots],
                         [("ripper-1", "/dev/sr0"), ("ok-2", "/dev/sr2")])

    def test_merge_live_status_and_drops_daemon(self):
        slots = configured_slots({})
        live = [{"worker": "ripper-1", "status": "running", "pid": 42,
                 "device": "/dev/sr0"},
                {"worker": "control-daemon", "status": "running"}]
        merged = merge_worker_status(slots, live,
                                     device_exists=lambda p: False)
        self.assertEqual(merged[0]["status"], "running")
        self.assertFalse(merged[0]["startable"])
        self.assertEqual(merged[1]["status"], "stopped")
        self.assertEqual(len(merged), 2)

    def test_control_service_slots_match(self):
        control = load_control_service()
        with mock.patch.dict(os.environ, {}, clear=True):
            slots = control.configured_slots({"default_device": "/dev/sr0"})
        self.assertEqual([s["worker"] for s in slots],
                         ["ripper-1", "ripper-2"])
        self.assertIsNotNone(control.slot_for("ripper-2", {}))
        self.assertIsNone(control.slot_for("nope", {}))

    def test_control_start_missing_device_is_clear_error(self):
        control = load_control_service()
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "rip-cycle.sh"
            script.write_text("#!/bin/sh\n")
            cfg = {"log_dir": Path(tmp) / "status",
                   "pid_dir": Path(tmp) / "pids",
                   "output_dir": Path(tmp) / "out",
                   "rip_cycle_script": str(script),
                   "default_device": "/dev/sr0"}
            with mock.patch.dict(os.environ,
                                 {"RIP_WORKER_REQUIRE_DEVICE": "true"}):
                payload, code = control.start_worker_process(
                    "ripper-1", "/dev/sr99", 5001, cfg)
            self.assertEqual(code, 409)
            self.assertIn("not present", payload["error"])


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.con = open_canonical(":memory:")

    def tearDown(self):
        self.con.close()

    def test_defaults_and_persist(self):
        self.assertEqual(get_int(self.con, "sync_interval_minutes"), 15)
        set_setting(self.con, "sync_interval_minutes", "30")
        self.con.commit()
        self.assertEqual(get_int(self.con, "sync_interval_minutes"), 30)
        self.assertTrue(get_bool(self.con, "alerts_enabled"))
        with self.assertRaises(ValueError):
            set_setting(self.con, "nope", "1")


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.con = open_canonical(":memory:")
        self.sent = []

    def tearDown(self):
        self.con.close()

    def sender(self, url, content):
        self.sent.append(content)
        return 204

    def test_opened_and_recovered_send_once(self):
        env = {"DISCORD_WEBHOOK_URL": "https://example.invalid/hook"}
        cards = [{"system": "jellyfin", "check": "api", "status": "error",
                  "summary": "unreachable", "transition": "opened"}]
        report = dispatch_alerts(self.con, cards, env, sender=self.sender)
        self.assertEqual(report["sent"], 1)
        self.assertIn("jellyfin/api", self.sent[0])
        # Repeat inside cooldown: no second alert.
        cards[0]["transition"] = "updated"
        report = dispatch_alerts(self.con, cards, env, sender=self.sender)
        self.assertEqual(report["sent"], 0)
        # Recovery alerts.
        cards[0].update(status="ok", transition="resolved",
                        summary="back")
        report = dispatch_alerts(self.con, cards, env, sender=self.sender)
        self.assertEqual(report["sent"], 1)
        self.assertIn("recovered", self.sent[-1])

    def test_no_webhook_and_disabled_are_plain(self):
        cards = [{"system": "disk", "check": "library_free",
                  "status": "warn", "summary": "low",
                  "transition": "opened"}]
        report = dispatch_alerts(self.con, cards, {}, sender=self.sender)
        self.assertEqual(report["sent"], 0)
        self.assertIn("not set", report["skipped"])
        set_setting(self.con, "alerts_enabled", "false")
        self.con.commit()
        report = dispatch_alerts(
            self.con, cards, {"DISCORD_WEBHOOK_URL": "x"},
            sender=self.sender)
        self.assertFalse(report["enabled"])

    def test_format(self):
        text = format_alert({"system": "disk", "check": "library_free",
                             "alert": "opened", "summary": "90 GB free"})
        self.assertIn("disk/library_free", text)


class FakeJellyfin:
    def __init__(self):
        self.scan_triggered = False

    def movies_library(self):
        return {"id": "lib1", "name": "Movies",
                "locations": ["/media/Movies"]}

    def fetch_movies(self, library_id):
        return [{"Id": "jf1", "Name": "Cars", "ProductionYear": 2006,
                 "Path": "/media/Movies/Cars (2006)/Cars.mkv",
                 "ProviderIds": {"Tmdb": "920"}, "ImageTags": {}}]

    def trigger_library_scan(self):
        self.scan_triggered = True
        return 204


class SchedulerTest(unittest.TestCase):
    def test_cycle_isolates_failures_and_never_touches_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "canonical.db"
            con = open_canonical(db_path)
            try:
                env = {"JELLYFIN_URL": "http://jf.invalid",
                       "JELLYFIN_API_KEY": "k",
                       "STATION_DB_PATH": str(Path(tmp) / "nope.db"),
                       "QUEUE_DB_PATH": str(Path(tmp) / "nope2.db"),
                       "MOVIES_DIR": tmp,
                       "TRANSCODE_PAUSE_FILE": str(Path(tmp) / "PAUSE")}
                fake = FakeJellyfin()
                report = run_sync_cycle(con, env=env, db_path=db_path,
                                        trigger_scan=True,
                                        jellyfin_client=fake)
                self.assertTrue(fake.scan_triggered)
                self.assertEqual(report["jellyfin"]["fetched"], 1)
                self.assertIn("missing", report["backfill"]["station"])
                self.assertIn("health", report)
                self.assertIn("backup", report)
                # Second cycle: idempotent Jellyfin counts.
                report2 = run_sync_cycle(con, env=env, db_path=db_path,
                                         jellyfin_client=fake)
                self.assertEqual(report2["jellyfin"]["created_items"], 0)
            finally:
                con.close()

    def test_loop_rereads_interval_and_stops(self):
        sleeps = []
        cycles = scheduler_loop(
            max_cycles=2, sleep=sleeps.append,
            cycle_fn=lambda con: {"jellyfin": {"fetched": 0}})
        self.assertEqual(cycles, 2)
        self.assertEqual(sleeps, [15 * 60])


class OwnedImportTest(unittest.TestCase):
    def setUp(self):
        self.con = open_canonical(":memory:")
        self.con.execute(
            "INSERT INTO titles (kind, title, year, metadata_source,"
            " created_at, updated_at) VALUES ('movie', 'Cars', 2006,"
            " 'jellyfin', 'now', 'now')")
        self.con.commit()

    def tearDown(self):
        self.con.close()

    def test_parse_and_import_text_idempotent(self):
        rows = bf.parse_owned_text(
            "# have list\nCars (2006)\n- Unknown Movie (1999)\n\n")
        self.assertEqual(len(rows), 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "have.txt"
            path.write_text("Cars (2006)\nUnknown Movie (1999)\n")
            first = bf.backfill_owned_text(self.con, path, "have-list",
                                           "keep")
            self.con.commit()
            second = bf.backfill_owned_text(self.con, path, "have-list",
                                            "keep")
            self.con.commit()
        self.assertEqual(first["inserted"], 2)
        self.assertEqual(first["linked_title"], 1)
        self.assertEqual(second["existing"], 2)
        # Owned-but-not-in-library still answers lookup.
        result = lookup(self.con, "Unknown Movie")
        self.assertTrue(result["found"])
        self.assertIn("Owned disc", result["results"][0]["badges"])


class FakeKeyClient:
    keys = [{"AppName": "Seerr", "AccessToken": "seerr-key",
             "DateCreated": "2026-01-01"}]

    def __init__(self, key):
        self.key = key

    def list_api_keys(self):
        return list(type(self).keys)

    def create_api_key(self, app):
        type(self).keys.append(
            {"AppName": app, "AccessToken": "ripper-key",
             "DateCreated": "2026-12-21"})
        return 204

    def movies_library(self):
        return {"id": "lib", "name": "Movies", "locations": []}


class JellyfinKeyTest(unittest.TestCase):
    def test_creates_dedicated_key_and_updates_env(self):
        FakeKeyClient.keys = [dict(FakeKeyClient.keys[0])]
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("JELLYFIN_API_KEY=seerr-key\nOTHER=1\n")
            report = ensure_dedicated_key(
                FakeKeyClient, {"JELLYFIN_API_KEY": "seerr-key"}, env_path)
            self.assertEqual(report["status"], "updated")
            self.assertTrue(report["created"])
            text = env_path.read_text()
            self.assertIn("JELLYFIN_API_KEY=ripper-key", text)
            self.assertIn("OTHER=1", text)
            self.assertNotIn("ripper-key", json.dumps(report))
            self.assertTrue(Path(report["env_backup"]).exists())
            # Re-run: already dedicated, no churn.
            report2 = ensure_dedicated_key(
                FakeKeyClient, {"JELLYFIN_API_KEY": "ripper-key"},
                env_path)
            self.assertEqual(report2["status"], "already_dedicated")

    def test_update_env_value_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("A=1\n")
            update_env_value(env_path, "B", "2")
            self.assertEqual(env_path.read_text(), "A=1\nB=2\n")


class RepoWiringTest(unittest.TestCase):
    """The Dec 21 failures were wiring, not logic: pin them down."""

    def test_dashboard_registers_canonical_and_redirects_root(self):
        text = (REPO / "station" / "dashboard.py").read_text()
        self.assertIn("register_canonical(app, cfg)", text)
        self.assertIn('redirect("/overview")', text)
        # Worker proxy must stay in-container, never the LAN IP:8000
        # (that is Portainer; it made the worker list look empty).
        self.assertIn("127.0.0.1", text)
        proxy = text.split("def _control_url")[1].split("def _proxy")[0]
        self.assertNotIn("external_address", proxy)

    def test_compose_has_no_review_and_maps_drives(self):
        text = (REPO / "docker-compose.yml").read_text()
        self.assertNotIn("\n  review:", text)
        self.assertIn("CANONICAL_DB_PATH=/app/data/canonical.db", text)
        self.assertIn("RIP_WORKERS=", text)
        self.assertIn("/dev/sr0:/dev/sr0", text)

    def test_entrypoint_supervises_scheduler(self):
        text = (REPO / "app" / "entrypoint.sh").read_text()
        self.assertIn("python3 -m canonical scheduler", text)


try:
    import flask  # noqa: F401
    HAVE_FLASK = True
except ImportError:
    HAVE_FLASK = False


@unittest.skipUnless(HAVE_FLASK, "flask not installed")
class DashboardPagesTest(unittest.TestCase):
    def test_pages_render_and_workers_listed_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "canonical.db")
            env = {"CANONICAL_DB_PATH": db_path,
                   "WORKER_CONTROL_URL": "http://127.0.0.1:9"}
            with mock.patch.dict(os.environ, env):
                from station.dashboard import make_app
                cfg = {"dashboard": {"external_address": "192.168.0.150"},
                       "paths": {"data_dir": tmp,
                                 "media_root": tmp,
                                 "output_root": tmp},
                       "schedule": {"enforce": True, "window_start": 22,
                                    "window_end": 6},
                       "thermal": {"pause_above_c": 88,
                                   "resume_below_c": 80},
                       "encoder": {"backend": "vaapi"},
                       "eta": {"default_speed": {}, "default_ratio": {}}}
                client = make_app(cfg).test_client()
                self.assertEqual(client.get("/").status_code, 302)
                for page in ("/overview", "/library", "/lookup",
                             "/transcode", "/ripper", "/health",
                             "/settings"):
                    resp = client.get(page)
                    self.assertEqual(resp.status_code, 200, page)
                status = client.get("/api/ripping/status").get_json()
                self.assertTrue(status["offline"])
                self.assertEqual(
                    [w["worker"] for w in status["workers"]],
                    ["ripper-1", "ripper-2"])
                ripper_html = client.get("/ripper").get_data(as_text=True)
                self.assertIn("ripworkers", ripper_html)


if __name__ == "__main__":
    unittest.main()


class ReachableUrlTest(unittest.TestCase):
    def test_localhost_rewritten_in_container_only(self):
        from canonical.env import reachable_url
        self.assertEqual(
            reachable_url("http://127.0.0.1:8096", in_container=True),
            "http://host.docker.internal:8096")
        self.assertEqual(
            reachable_url("http://127.0.0.1:8096", in_container=False),
            "http://127.0.0.1:8096")
        self.assertEqual(
            reachable_url("http://192.168.0.150:7878", in_container=True),
            "http://192.168.0.150:7878")

    def test_muted_alerts_filtered(self):
        con = open_canonical(":memory:")
        try:
            set_setting(con, "alerts_muted", "radarr:*")
            con.commit()
            sent = []
            cards = [{"system": "radarr", "check": "health:x",
                      "status": "error", "summary": "known",
                      "transition": "opened"}]
            report = dispatch_alerts(
                con, cards, {"DISCORD_WEBHOOK_URL": "x"},
                sender=lambda u, c: sent.append(c) or 204)
            self.assertEqual(report["sent"], 0)
            self.assertEqual(sent, [])
        finally:
            con.close()


class CycleLockTest(unittest.TestCase):
    def test_other_process_cycle_refused_not_locked_db(self):
        import fcntl
        from canonical.scheduler import _cycle_file_lock, run_sync_cycle
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "canonical.db"
            con = open_canonical(db)
            try:
                with _cycle_file_lock(db) as held:
                    self.assertTrue(held)
                    report = run_sync_cycle(con, env={}, db_path=db)
                self.assertIn("already running", report["skipped"])
            finally:
                con.close()
