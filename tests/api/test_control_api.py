#!/usr/bin/env python3
"""Real HTTP API tests for app/control-service.py."""

import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTROL_SERVICE_PATH = REPO_ROOT / "app" / "control-service.py"

spec = importlib.util.spec_from_file_location("control_service", CONTROL_SERVICE_PATH)
control_service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control_service)


class TestControlAPI(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(
            os.environ,
            {
                "RIPPER_LOG_DIR": str(Path(self.tmpdir.name) / "status"),
                "RIPPER_PID_DIR": str(Path(self.tmpdir.name) / "pids"),
                "RIPPER_OUTPUT_DIR": str(Path(self.tmpdir.name) / "output"),
                "RIP_CYCLE_SCRIPT": "/app/movie_ripper/runtime/rip-cycle.sh",
            },
        )
        self.env_patch.start()

        self.server = HTTPServer(("127.0.0.1", 0), control_service.ControlHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health(self):
        status, payload = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "ok"})

    def test_status_lists_control_daemon(self):
        status, payload = self._request("GET", "/api/workers/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["workers"][0]["worker"], "control-daemon")

    def test_start_rejects_invalid_worker_id(self):
        status, payload = self._request("POST", "/api/workers/start", {"worker": "../bad"})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    @patch.object(control_service.subprocess, "Popen")
    def test_start_and_stop_worker_lifecycle(self, mock_popen):
        mock_proc = MagicMock()
        mock_proc.pid = 999999
        mock_popen.return_value = mock_proc

        status, payload = self._request(
            "POST", "/api/workers/start", {"worker": "ripper-1", "device": "/dev/sr0"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(payload["action"], "started")
        self.assertEqual(payload["pid"], 999999)
        mock_popen.assert_called_once()

        status, stop_payload = self._request("POST", "/api/workers/stop", {"worker": "ripper-1"})
        self.assertEqual(status, 200)
        self.assertEqual(stop_payload["action"], "stopped")

    def test_not_found(self):
        status, payload = self._request("GET", "/nonexistent")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()
