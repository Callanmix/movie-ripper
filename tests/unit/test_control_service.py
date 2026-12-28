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
        for needle in ("dvd+rw-tools", "procps",
                       "COPY --from=docker:cli"):
            self.assertIn(needle, dockerfile)


if __name__ == "__main__":
    unittest.main()
