"""Worker-control tests: per-worker env identity (Dec 28, 2026).

Starting a second rip worker used to stop the first: the control
service passed worker/device/log-dir as argv, rip-cycle.sh reads
env, so every worker collapsed to identity 'default' on /dev/sr0
and died on host paths leaking in via the compose env_file.
"""
import importlib.util
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "control_service", ROOT / "app" / "control-service.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class WorkerEnvTest(unittest.TestCase):
    def test_env_overrides_host_paths_and_identity(self):
        os.environ["MOVIE_RIPPER_LOG_ROOT"] = "/home/callanmix/logs"
        os.environ["RIP_DEVICE"] = "/dev/sr0"
        try:
            env = control.worker_env(
                "ripper-2", "/dev/sr0",
                pathlib.Path("/app/workers/status/ripper-2"),
                pathlib.Path("/ripper/output/ripper-2"))
        finally:
            os.environ.pop("MOVIE_RIPPER_LOG_ROOT", None)
        self.assertEqual(env["MOVIE_RIPPER_WORKER_ID"], "ripper-2")
        self.assertEqual(env["RIP_DEVICE"], "/dev/sr0")
        self.assertEqual(env["MOVIE_RIPPER_LOG_DIR"],
                         "/app/workers/status/ripper-2")
        self.assertNotIn("/home/callanmix",
                         env["MOVIE_RIPPER_LOG_ROOT"])
        self.assertEqual(env["MOVIE_RIPPER_MAKEMKV_DEV_BIND"], "1")
        self.assertTrue(env["MOVIE_RIPPER_QUEUE_DB"].startswith(
            "/app/movie_ripper/system/database/"))

    def test_env_pops_inherited_device_pins(self):
        # P0: stale pins in the app env must not point a worker at
        # another worker's drive.
        os.environ["AUDIO_CD_SG_DEVICE"] = "/dev/sg9"
        os.environ["MAKEMKV_DISC_PATH"] = "dev:/dev/sr9"
        os.environ["MOVIE_RIPPER_RUN_ID"] = "stale-run"
        try:
            env = control.worker_env(
                "ripper-1", "/dev/sr1",
                pathlib.Path("/app/workers/status/ripper-1"),
                pathlib.Path("/ripper/output/ripper-1"))
        finally:
            for k in ("AUDIO_CD_SG_DEVICE", "MAKEMKV_DISC_PATH",
                      "MOVIE_RIPPER_RUN_ID"):
                os.environ.pop(k, None)
        self.assertEqual(env["MAKEMKV_DISC_PATH"], "dev:/dev/sr1")
        self.assertNotIn("MOVIE_RIPPER_RUN_ID", env)
        # sg is re-resolved for this device or absent, never sg9.
        self.assertNotEqual(env.get("AUDIO_CD_SG_DEVICE"), "/dev/sg9")


class StartWorkersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.cfg = {
            "log_dir": base / "status",
            "pid_dir": base / "pids",
            "output_dir": base / "output",
            "rip_cycle_script": str(base / "rip-cycle.sh"),
            "default_device": "/dev/sr0",
        }
        pathlib.Path(self.cfg["rip_cycle_script"]).write_text(
            "#!/bin/bash\n"
            "echo \"worker=$MOVIE_RIPPER_WORKER_ID "
            "device=$RIP_DEVICE log=$MOVIE_RIPPER_LOG_DIR\"\n"
            "sleep 30\n")
        os.environ["RIP_WORKER_REQUIRE_DEVICE"] = "false"
        self.started = []

    def tearDown(self):
        for worker in self.started:
            control.stop_worker_process(worker, self.cfg)
        os.environ.pop("RIP_WORKER_REQUIRE_DEVICE", None)
        self.tmp.cleanup()

    def test_two_workers_run_with_distinct_identity(self):
        for worker, device in (("ripper-1", "/dev/sr1"),
                               ("ripper-2", "/dev/sr0"),
                               ("ripper-3", "/dev/sr2")):
            payload, code = control.start_worker_process(
                worker, device, 5001, self.cfg)
            self.assertEqual(code, 201, payload)
            self.started.append(worker)
        time.sleep(0.5)
        for worker, device in (("ripper-1", "/dev/sr1"),
                               ("ripper-2", "/dev/sr0"),
                               ("ripper-3", "/dev/sr2")):
            log = (self.cfg["log_dir"] / worker
                   / "rip-cycle.log").read_text()
            self.assertIn(f"worker={worker} device={device}", log)
            pid = int((self.cfg["pid_dir"]
                       / f"{worker}.pid").read_text())
            self.assertTrue(control.is_worker_pid(pid, worker))

    def test_reused_pid_is_not_a_running_worker(self):
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            self.assertTrue(control.is_pid_running(sleeper.pid))
            self.assertFalse(
                control.is_worker_pid(sleeper.pid, "ripper-1"))
        finally:
            sleeper.terminate()
            sleeper.wait()


class StartStopGuardTest(unittest.TestCase):
    """P0: device ownership, instant-death start, stop waits."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.cfg = {
            "log_dir": base / "status",
            "pid_dir": base / "pids",
            "output_dir": base / "output",
            "rip_cycle_script": str(base / "rip-cycle.sh"),
            "default_device": "/dev/sr0",
        }
        pathlib.Path(self.cfg["rip_cycle_script"]).write_text(
            "#!/bin/bash\nsleep 30\n")
        os.environ["RIP_WORKER_REQUIRE_DEVICE"] = "false"
        self.started = []

    def tearDown(self):
        for worker in self.started:
            control.stop_worker_process(worker, self.cfg)
        os.environ.pop("RIP_WORKER_REQUIRE_DEVICE", None)
        self.tmp.cleanup()

    def test_second_worker_on_same_device_rejected(self):
        payload, code = control.start_worker_process(
            "ripper-1", "/dev/sr0", 5001, self.cfg)
        self.assertEqual(code, 201, payload)
        self.started.append("ripper-1")
        payload, code = control.start_worker_process(
            "ripper-2", "/dev/sr0", 5001, self.cfg)
        self.assertEqual(code, 409, payload)
        self.assertIn("already owned", payload["error"])

    def test_instant_death_start_reports_failure(self):
        pathlib.Path(self.cfg["rip_cycle_script"]).write_text(
            "#!/bin/bash\necho boom >&2\nexit 3\n")
        payload, code = control.start_worker_process(
            "ripper-1", "/dev/sr0", 5001, self.cfg)
        self.assertEqual(code, 500, payload)
        self.assertIn("exited immediately", payload["error"])
        self.assertFalse(
            (self.cfg["pid_dir"] / "ripper-1.pid").exists())

    def test_stop_waits_and_clears_only_after_exit(self):
        payload, code = control.start_worker_process(
            "ripper-1", "/dev/sr0", 5001, self.cfg)
        self.assertEqual(code, 201, payload)
        pid = payload["pid"]
        result = control.stop_worker_process(
            "ripper-1", self.cfg, term_timeout=5, kill_timeout=2)
        self.assertEqual(result["action"], "stopped")
        self.assertFalse(control.is_worker_pid(pid, "ripper-1"))
        self.assertFalse(
            (self.cfg["pid_dir"] / "ripper-1.pid").exists())


class ComposeShapeTest(unittest.TestCase):
    def test_no_stale_drive_pins_and_socket_mounted(self):
        compose = (ROOT / "docker-compose.yml").read_text()
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock",
                      compose)
        self.assertIn("DOCKER_GID", compose)
        self.assertNotIn("MAKEMKV_SG_DEVICE", compose)
        self.assertNotIn("usb-ASUS", compose)
        # app + makemkv + whipper all bind /dev
        self.assertEqual(compose.count("- /dev:/dev"), 3)

    def test_image_has_rip_tools(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        for needle in ("dvd+rw-tools", "procps", "jq",
                       "COPY --from=docker:cli"):
            self.assertIn(needle, dockerfile)

    def test_compose_group_add_cdrom_disk(self):
        compose = (ROOT / "docker-compose.yml").read_text()
        # app (cdrom+disk), makemkv (cdrom+disk), whipper (disk;
        # primary group is cdrom via user 1000:24).
        self.assertGreaterEqual(compose.count("CDROM_GID"), 2)
        self.assertGreaterEqual(compose.count("DISK_GID"), 3)
        self.assertNotIn("SYS_RAWIO", compose)

    def test_shell_p0_markers(self):
        runtime = ROOT / "movie_ripper" / "runtime"
        cycle = (runtime / "rip-cycle.sh").read_text()
        self.assertIn("kill_container_whipper_for_device", cycle)
        self.assertIn("Drive $DEVICE missing - check USB/power", cycle)
        self.assertIn("Disc probes failing on $DEVICE", cycle)
        self.assertNotIn("/dev/sg2", cycle)
        self.assertNotIn("udisksctl", cycle)
        once = (runtime / "rip-once-core.sh").read_text()
        self.assertIn("run_inspect", once)
        self.assertIn("validate_manifest_provenance", once)
        self.assertNotIn("MANIFEST_REUSE", once)
        audio = (runtime / "rip-audio-cd.sh").read_text()
        self.assertIn("AUDIO_RIP_TIMEOUT:-7200", audio)
        notify = (runtime / "notify-discord.sh").read_text()
        self.assertEqual(notify.count("--max-time 10"), 4)
        for wrapper in ("cdrdao-wrapper", "cdparanoia-wrapper"):
            text = (runtime / "audio-cd" / wrapper).read_text()
            self.assertNotIn("/dev/sg2", text)
            self.assertIn("refusing to guess", text)
        whipper_conf = (runtime / "audio-cd" / "whipper-config"
                        / "whipper.conf").read_text()
        self.assertIn("eject = never", whipper_conf)


if __name__ == "__main__":
    unittest.main()


class CycleStatusMergeTest(unittest.TestCase):
    """Dec 28, 2026: page showed only running/stopped while a disc
    spun behind the completed-disc guard. Phase/detail/log tail
    from rip-cycle's status.json must reach the API payload."""

    def _worker_dir(self, cycle, log_lines=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = pathlib.Path(tmp.name) / "ripper-2"
        d.mkdir(parents=True)
        import json as _json
        (d / ".status.json").write_text(_json.dumps(
            {"worker": "ripper-2", "status": "running",
             "device": "/dev/sr0"}))
        (d / "status.json").write_text(_json.dumps(cycle))
        if log_lines:
            (d / "rip-cycle.log").write_text("\n".join(log_lines) + "\n")
        return d

    def test_guard_waiting_surfaces_detail_and_flag(self):
        d = self._worker_dir({
            "phase": "waiting",
            "detail": "Disc present in /dev/sr0 but already handled "
                      "(guard) - eject it, or use Retry disc",
            "phase_since": "2026-12-28T12:40:00-07:00",
        }, log_lines=["[RIP-CYCLE:ripper-2] guard wait"])
        info = control.read_worker_info(
            d / ".status.json", d / "ripper-2.pid")
        self.assertEqual(info["phase"], "waiting")
        self.assertTrue(info["disc_guard"])
        self.assertIn("already handled", info["detail"])
        self.assertEqual(info["phase_since"],
                         "2026-12-28T12:40:00-07:00")
        self.assertIn("guard wait", info["last_log_line"])

    def test_ripping_surfaces_run_log_tail(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = pathlib.Path(tmp.name) / "run1"
        run.mkdir()
        (run / "rip-once.stdout.log").write_text(
            "INFO:whipper:checking device\nRipping track 3 of 10\n")
        d = self._worker_dir({
            "phase": "ripping", "disc_label": "Audio CD",
            "media_type": "audio_cd", "run_dir": str(run),
            "detail": "Ripping Audio CD on /dev/sr0",
        })
        info = control.read_worker_info(
            d / ".status.json", d / "ripper-2.pid")
        self.assertEqual(info["phase"], "ripping")
        self.assertFalse(info["disc_guard"])
        self.assertEqual(info["disc_label"], "Audio CD")
        self.assertEqual(info["last_log_line"], "Ripping track 3 of 10")

class ProgressParseTest(unittest.TestCase):
    def test_whipper_track_progress(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = pathlib.Path(tmp.name)
        (run / "rip.log").write_text(
            "INFO:whipper.command.cd:ripping track 3 of 10: "
            "03 - Song.flac\n"
            "Reading track 3 of 10 (1 of 9) ...  50 %\n")
        got = control.parse_run_progress(run)
        self.assertEqual(got["progress_percent"], 25.0)
        self.assertIn("Track 3 of 10", got["progress_label"])

    def test_makemkv_prgv_progress(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = pathlib.Path(tmp.name)
        (run / "rip.log").write_text("PRGV:100,32768,65536\n")
        got = control.parse_run_progress(run)
        self.assertEqual(got["progress_percent"], 50.0)

    def test_no_progress_is_empty_not_invented(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = pathlib.Path(tmp.name)
        (run / "rip.log").write_text("starting\n")
        self.assertEqual(control.parse_run_progress(run), {})
