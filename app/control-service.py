#!/usr/bin/env python3
"""Worker Control HTTP API for managing movie ripper worker processes."""

import argparse
import json
import os
import re
import signal
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

WORKER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


def get_config():
    return {
        "log_dir": Path(os.environ.get("RIPPER_LOG_DIR", "/app/workers/status")),
        "pid_dir": Path(os.environ.get("RIPPER_PID_DIR", "/app/workers/pids")),
        "output_dir": Path(os.environ.get("RIPPER_OUTPUT_DIR", "/ripper/output")),
        "rip_cycle_script": os.environ.get(
            "RIP_CYCLE_SCRIPT", "/app/movie_ripper/runtime/rip-cycle.sh"
        ),
        "default_device": os.environ.get("RIP_DEVICE", "/dev/sr0"),
    }


def is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def read_worker_info(status_file: Path, pid_file: Path) -> dict | None:
    try:
        info = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            info["pid"] = pid
            info["status"] = "running" if is_pid_running(pid) else "stopped"
        except (OSError, ValueError):
            info["status"] = "unknown"
    return info


def stop_worker_process(worker_id: str, cfg: dict) -> dict:
    status_file = cfg["log_dir"] / worker_id / ".status.json"
    pid_file = cfg["pid_dir"] / f"{worker_id}.pid"

    pid = None
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None

    if pid and is_pid_running(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    if pid_file.exists():
        pid_file.unlink(missing_ok=True)

    if status_file.parent.exists():
        status_file.write_text(
            json.dumps({"worker": worker_id, "status": "stopped"}),
            encoding="utf-8",
        )

    return {"worker": worker_id, "action": "stopped", "pid": pid}


def start_worker_process(worker_id: str, device: str, port: int, cfg: dict) -> tuple[dict, int]:
    worker_log_dir = cfg["log_dir"] / worker_id
    worker_output_dir = cfg["output_dir"] / worker_id
    pid_file = cfg["pid_dir"] / f"{worker_id}.pid"
    status_file = worker_log_dir / ".status.json"

    if pid_file.exists():
        try:
            existing_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if is_pid_running(existing_pid):
                return {"error": f"worker '{worker_id}' is already running", "pid": existing_pid}, 409
        except (OSError, ValueError):
            pass

    cfg["pid_dir"].mkdir(parents=True, exist_ok=True)
    worker_log_dir.mkdir(parents=True, exist_ok=True)
    worker_output_dir.mkdir(parents=True, exist_ok=True)

    log_path = worker_log_dir / "rip-cycle.log"
    with open(log_path, "a", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            ["bash", cfg["rip_cycle_script"], worker_id, device, str(worker_log_dir)],
            cwd=str(worker_log_dir),
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    pid_file.write_text(str(proc.pid), encoding="utf-8")
    status_payload = {
        "worker": worker_id,
        "port": port,
        "status": "running",
        "pid": proc.pid,
        "device": device,
        "log": str(log_path),
    }
    status_file.write_text(json.dumps(status_payload), encoding="utf-8")

    return {
        "worker": worker_id,
        "action": "started",
        "pid": proc.pid,
        "log_dir": str(worker_log_dir),
        "status_file": str(status_file),
    }, 201


class ControlHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}

    def do_GET(self):
        cfg = get_config()

        if self.path == "/health":
            self.send_json({"status": "ok"})
            return

        if self.path.startswith("/api/workers/status"):
            workers = []
            if cfg["log_dir"].exists():
                for status_file in sorted(cfg["log_dir"].glob("*/.status.json")):
                    worker_id = status_file.parent.name
                    info = read_worker_info(status_file, cfg["pid_dir"] / f"{worker_id}.pid")
                    if info:
                        workers.append(info)

            workers.append(
                {
                    "worker": "control-daemon",
                    "status": "running",
                    "pid": os.getpid(),
                    "type": "service",
                }
            )
            self.send_json({"workers": workers, "count": len(workers)})
            return

        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        cfg = get_config()
        data = self._read_json_body()

        if self.path == "/api/workers/start":
            worker_id = data.get("worker", "worker-1")
            if not isinstance(worker_id, str) or not WORKER_ID_RE.match(worker_id):
                self.send_json({"error": "invalid worker id"}, 400)
                return
            port = int(data.get("port", 5001))
            device = str(data.get("device", cfg["default_device"]))
            try:
                payload, code = start_worker_process(worker_id, device, port, cfg)
                self.send_json(payload, code)
            except OSError as exc:
                self.send_json({"error": str(exc)}, 500)
            return

        if self.path == "/api/workers/stop":
            worker_id = data.get("worker")
            if not isinstance(worker_id, str) or not WORKER_ID_RE.match(worker_id):
                self.send_json({"error": "missing or invalid worker id"}, 400)
                return
            self.send_json(stop_worker_process(worker_id, cfg))
            return

        if self.path == "/api/workers/restart":
            worker_id = data.get("worker")
            if not isinstance(worker_id, str) or not WORKER_ID_RE.match(worker_id):
                self.send_json({"error": "missing or invalid worker id"}, 400)
                return
            port = int(data.get("port", 5001))
            device = str(data.get("device", cfg["default_device"]))
            stop_worker_process(worker_id, cfg)
            try:
                payload, code = start_worker_process(worker_id, device, port, cfg)
                payload["action"] = "restarted"
                self.send_json(payload, 200 if code == 201 else code)
            except OSError as exc:
                self.send_json({"error": str(exc)}, 500)
            return

        self.send_json({"error": "not found"}, 404)


def main():
    parser = argparse.ArgumentParser(description="Worker Control Service")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKER_CONTROL_PORT", "8000")))
    args = parser.parse_args()

    server = HTTPServer((args.host, args.port), ControlHandler)
    print(f"Worker Control API listening on {args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
