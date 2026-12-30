#!/usr/bin/env python3
"""Worker Control HTTP API for managing movie ripper worker processes."""

import argparse
import json
import os
import re
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WORKER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
DEVICE_RE = re.compile(r"^/dev/sr\d+$")
# Same slot spec as canonical/workers.py (this service runs standalone).
DEFAULT_SLOTS = (("ripper-1", "/dev/sr0"), ("ripper-2", "/dev/sr1"))


def parse_slots(spec):
    slots, seen = [], set()
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        name, sep, device = part.partition(":")
        name, device = name.strip(), device.strip()
        if not sep or not WORKER_ID_RE.match(name):
            continue
        if not DEVICE_RE.match(device) or name in seen:
            continue
        seen.add(name)
        slots.append({"worker": name, "device": device})
    return slots


def registry_slots():
    """Slots exported by the drive manager (Phase 4)."""
    path = Path(os.environ.get(
        "DRIVE_REGISTRY_PATH", "/app/data/drive-registry.json"))
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    slots = []
    for slot in data.get("slots", []):
        worker, device = slot.get("worker"), slot.get("device")
        if (isinstance(worker, str) and WORKER_ID_RE.match(worker)
                and isinstance(device, str) and DEVICE_RE.match(device)):
            slots.append({"worker": worker, "device": device})
    return slots


def configured_slots(cfg=None):
    slots = parse_slots(os.environ.get("RIP_WORKERS"))
    if slots:
        return slots
    slots = registry_slots()
    if slots:
        return slots
    first = (cfg or {}).get("default_device") or DEFAULT_SLOTS[0][1]
    slots = [{"worker": DEFAULT_SLOTS[0][0], "device": first}]
    if first != DEFAULT_SLOTS[1][1]:
        slots.append({"worker": DEFAULT_SLOTS[1][0],
                      "device": DEFAULT_SLOTS[1][1]})
    return slots


def slot_for(worker_id, cfg=None):
    for slot in configured_slots(cfg):
        if slot["worker"] == worker_id:
            return slot
    return None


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


def is_worker_pid(pid: int, worker_id: str) -> bool:
    """True only if pid is alive AND is this worker's rip-cycle.

    Workers that die instantly (Dec 28, 2026: mkdir permission
    denied) leave pid files behind; the pid gets reused by other
    container processes and a bare kill(pid, 0) then reports a
    dead worker as running.
    """
    if not is_pid_running(pid):
        return False
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes() \
            .replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return False
    return "rip-cycle" in cmdline and worker_id in cmdline


def sg_device_for(device: str) -> str:
    """The /dev/sgN paired with /dev/srN, via sysfs ('' if unknown)."""
    name = Path(device).name
    generic = Path(f"/sys/block/{name}/device/scsi_generic")
    try:
        entries = sorted(e.name for e in generic.iterdir())
    except OSError:
        return ""
    return f"/dev/{entries[0]}" if entries else ""


def worker_env(worker_id: str, device: str, log_dir: Path,
               output_dir: Path) -> dict:
    """Per-worker environment for rip-cycle.sh.

    rip-cycle reads identity/device/log paths from env, not argv
    (the old host run-worker injected them). Without this every
    worker collapses to identity 'default' on /dev/sr0 with a
    shared log dir, and host paths leaking in via the compose
    env_file (MOVIE_RIPPER_LOG_ROOT=/home/callanmix/...) make
    mkdir fail inside the container, killing the worker at start.
    """
    env = dict(os.environ)
    # P0: never inherit device/run pins from the app environment --
    # a stale AUDIO_CD_SG_DEVICE/MAKEMKV_DISC_PATH points a worker
    # at another worker's drive. Pop first, then set per-worker.
    for pin in ("AUDIO_CD_SG_DEVICE", "MAKEMKV_DISC_PATH",
                "MAKEMKV_SG_DEVICE", "MOVIE_RIPPER_RUN_ID",
                "MOVIE_RIPPER_RUN_DIR", "DISC_LABEL", "DISC_ID",
                "DEVICE", "RIP_DEVICE"):
        env.pop(pin, None)
    env.update({
        "HOME": "/app",
        "MOVIE_RIPPER_WORKER_ID": worker_id,
        "MOVIE_RIPPER_WORKER_NAME": worker_id,
        "RIP_DEVICE": device,
        "DEVICE": device,
        "MAKEMKV_DISC_PATH": f"dev:{device}",
        "MOVIE_RIPPER_LOG_DIR": str(log_dir),
        "MOVIE_RIPPER_LOG_ROOT": str(log_dir.parent),
        "MOVIE_RIPPER_LAST_DISC_TOKEN_FILE":
            str(log_dir / "last-disc-token"),
        "MOVIE_RIPPER_OUTPUT_ROOT": str(output_dir),
        "MOVIE_RIPPER_OUTPUT_DIR": str(output_dir.parent),
        # Queue DB is bind-mounted at this container path; the
        # env_file value is a host path and db_recorder dies on it.
        "MOVIE_RIPPER_QUEUE_DB":
            "/app/movie_ripper/system/database/"
            "media-ripper-queue.db",
        # makemkv/whipper bind /dev (compose), so no sg remapping
        # or container recreate is needed before a rip; concurrent
        # workers must never recreate the shared makemkv container.
        "MOVIE_RIPPER_MAKEMKV_DEV_BIND": "1",
    })
    sg = sg_device_for(device)
    if sg:
        env["AUDIO_CD_SG_DEVICE"] = sg
    return env


def _log_tail(path: Path, lines: int = 8) -> list[str]:
    try:
        data = path.read_bytes()[-65536:]
    except OSError:
        return []
    text = data.decode("utf-8", "replace")
    return [ln.rstrip() for ln in text.splitlines() if ln.strip()][-lines:]


def parse_run_progress(run_dir: Path) -> dict:
    """Best-effort progress from the current run log.

    Whipper (audio): 'ripping track N of M' plus cdparanoia
    'Reading track N ... P %' gives an overall percent. MakeMKV
    robot mode: PRGV:current,total,max. Returns {} when the log
    has nothing parseable yet -- the page then shows phase only,
    never an invented percent.
    """
    text = ""
    for name in ("rip.log", "rip-once.stdout.log"):
        try:
            text = (run_dir / name).read_bytes()[-262144:] \
                .decode("utf-8", "replace")
        except OSError:
            continue
        if text.strip():
            break
    if not text:
        return {}
    tracks = re.findall(r"ripping track (\d+) of (\d+)", text, re.I)
    if tracks:
        track, total = (int(tracks[-1][0]), int(tracks[-1][1]))
        if total > 0:
            reads = re.findall(
                r"Reading track \d+.*?(\d+)\s*%", text)
            within = int(reads[-1]) if reads else 0
            pct = ((track - 1) + within / 100.0) / total * 100.0
            return {"progress_percent": round(min(pct, 100.0), 1),
                    "progress_label":
                        f"Track {track} of {total} ({within}% of track)"}
    prgv = re.findall(r"PRGV:(\d+),(\d+),(\d+)", text)
    if prgv:
        _cur, total, maximum = (int(x) for x in prgv[-1])
        if maximum > 0:
            return {"progress_percent":
                        round(min(total / maximum * 100.0, 100.0), 1),
                    "progress_label": "Copying titles"}
    return {}


def merge_cycle_status(info: dict, worker_dir: Path) -> dict:
    """Fold rip-cycle's status.json (phase/detail/disc) and the
    current run log tail into the control status payload.

    The page only ever saw running/stopped because this API read
    its own .status.json and ignored rip-cycle's status.json in
    the same directory (Dec 28, 2026: disc spinning, page silent).
    """
    try:
        cycle = json.loads(
            (worker_dir / "status.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cycle = {}
    if isinstance(cycle, dict):
        for key in ("phase", "detail", "disc_label", "media_type",
                    "run_id", "run_dir", "phase_since",
                    "last_updated", "started_at", "ended_at",
                    "title", "message"):
            if cycle.get(key):
                info[key] = cycle[key]
        # Video progress written by rip-once's monitor; audio
        # progress is parsed from the whipper log below.
        for key in ("progress", "total_files", "ripped_files"):
            if isinstance(cycle.get(key), (int, float)):
                info[key] = cycle[key]
    info.setdefault("phase", "stopped" if info.get("status") != "running"
                    else "starting")
    info["disc_guard"] = bool(
        info.get("phase") == "waiting"
        and "already handled (guard)" in str(info.get("detail") or ""))
    # Live activity: last lines of the current run's log (whipper
    # track progress, makemkv messages) or the watcher log.
    tail: list[str] = []
    run_dir = Path(str(info.get("run_dir") or ""))
    if info.get("phase") in ("ripping", "inspecting", "copying") \
            and run_dir.is_dir():
        for name in ("rip-once.stdout.log", "rip.log"):
            tail = _log_tail(run_dir / name)
            if tail:
                break
        info.update(parse_run_progress(run_dir))
        if "progress_percent" not in info \
                and isinstance(info.get("progress"), (int, float)) \
                and info["progress"] > 0:
            info["progress_percent"] = float(info["progress"])
            if info.get("total_files"):
                info["progress_label"] = (
                    f"{info.get('ripped_files', 0)} of "
                    f"{info['total_files']} titles")
    if not tail:
        tail = _log_tail(worker_dir / "rip-cycle.log", lines=5)
    if tail:
        info["log_tail"] = tail
        info["last_log_line"] = tail[-1][:200]
    return info


def read_worker_info(status_file: Path, pid_file: Path) -> dict | None:
    try:
        info = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        info = {}
    if not isinstance(info, dict):
        info = {}
    info = merge_cycle_status(info, status_file.parent)
    if not info:
        return None

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            info["pid"] = pid
            worker_id = status_file.parent.name
            info["status"] = ("running"
                              if is_worker_pid(pid, worker_id)
                              else "stopped")
        except (OSError, ValueError):
            info["status"] = "unknown"
    return info


# P0 control plane: start/stop for one worker are serialized, stop
# waits for actual exit before clearing pid/status, start refuses a
# device another running worker owns, and start verifies the child
# survived briefly before reporting success. The old code cleared
# pid/status immediately on stop (a still-dying worker could then
# be "restarted" onto the same drive) and reported started for
# workers that died instantly.
_worker_locks: dict[str, threading.Lock] = {}
_worker_locks_guard = threading.Lock()


def _worker_lock(worker_id: str) -> threading.Lock:
    with _worker_locks_guard:
        return _worker_locks.setdefault(worker_id, threading.Lock())


def _wait_worker_exit(pid: int, worker_id: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done == pid:
                return True
        except (ChildProcessError, OSError):
            pass
        if not is_worker_pid(pid, worker_id):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _signal_worker(pid: int, sig: int) -> None:
    try:
        os.killpg(os.getpgid(pid), sig)
    except OSError:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def _running_worker_device(worker_id: str, cfg: dict) -> str:
    """Device a running worker owns (status file, else argv)."""
    status_file = cfg["log_dir"] / worker_id / ".status.json"
    try:
        info = json.loads(status_file.read_text(encoding="utf-8"))
        if isinstance(info, dict) and info.get("device"):
            return str(info["device"])
    except (OSError, json.JSONDecodeError):
        pass
    pid_file = cfg["pid_dir"] / f"{worker_id}.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes() \
            .replace(b"\0", b" ").decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""
    match = re.search(r"/dev/sr\d+", cmdline)
    return match.group(0) if match else ""


def stop_worker_process(worker_id: str, cfg: dict,
                        term_timeout: float = 10.0,
                        kill_timeout: float = 5.0) -> dict:
    with _worker_lock(worker_id):
        return _stop_worker_locked(worker_id, cfg,
                                   term_timeout, kill_timeout)


def _stop_worker_locked(worker_id: str, cfg: dict,
                        term_timeout: float,
                        kill_timeout: float) -> dict:
    status_file = cfg["log_dir"] / worker_id / ".status.json"
    pid_file = cfg["pid_dir"] / f"{worker_id}.pid"

    pid = None
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None

    if pid and is_worker_pid(pid, worker_id):
        _signal_worker(pid, signal.SIGTERM)
        if not _wait_worker_exit(pid, worker_id, term_timeout):
            _signal_worker(pid, signal.SIGKILL)
            if not _wait_worker_exit(pid, worker_id, kill_timeout):
                # Still alive: do NOT clear pid/status -- the page
                # must keep showing it running and start must keep
                # refusing a second worker on this drive.
                return {"worker": worker_id, "action": "stop_timeout",
                        "pid": pid, "status": "running",
                        "error": f"worker '{worker_id}' (pid {pid}) "
                                 "did not exit after SIGTERM+SIGKILL"}

    if pid_file.exists():
        pid_file.unlink(missing_ok=True)

    if status_file.parent.exists():
        status_file.write_text(
            json.dumps({"worker": worker_id, "status": "stopped"}),
            encoding="utf-8",
        )

    return {"worker": worker_id, "action": "stopped", "pid": pid}


def start_worker_process(worker_id: str, device: str, port: int, cfg: dict) -> tuple[dict, int]:
    with _worker_lock(worker_id):
        return _start_worker_locked(worker_id, device, port, cfg)


def _start_worker_locked(worker_id: str, device: str, port: int, cfg: dict) -> tuple[dict, int]:
    worker_log_dir = cfg["log_dir"] / worker_id
    worker_output_dir = cfg["output_dir"] / worker_id
    pid_file = cfg["pid_dir"] / f"{worker_id}.pid"
    status_file = worker_log_dir / ".status.json"

    if pid_file.exists():
        try:
            existing_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if is_worker_pid(existing_pid, worker_id):
                return {"error": f"worker '{worker_id}' is already running", "pid": existing_pid}, 409
        except (OSError, ValueError):
            pass

    if not DEVICE_RE.match(device or ""):
        return {"error": f"invalid device '{device}' (want /dev/srN)"}, 400

    # One drive, one worker: refuse if another running worker owns it.
    if cfg["pid_dir"].exists():
        for other_pid_file in sorted(cfg["pid_dir"].glob("*.pid")):
            other = other_pid_file.stem
            if other == worker_id:
                continue
            try:
                other_pid = int(
                    other_pid_file.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
            if (is_worker_pid(other_pid, other)
                    and _running_worker_device(other, cfg) == device):
                return {"error": f"{device} is already owned by "
                                 f"running worker '{other}'",
                        "pid": other_pid}, 409

    if not Path(cfg["rip_cycle_script"]).exists():
        return {"error": "rip-cycle script missing in container: "
                         + cfg["rip_cycle_script"]}, 500
    if os.environ.get("RIP_WORKER_REQUIRE_DEVICE", "true").lower() not in (
            "0", "false", "no") and not Path(device).exists():
        return {"error": f"{device} is not present in the app container; "
                         "check the drive is plugged in and mapped in "
                         "docker-compose.yml, then recreate the app "
                         "container"}, 409
    cfg["pid_dir"].mkdir(parents=True, exist_ok=True)
    worker_log_dir.mkdir(parents=True, exist_ok=True)
    worker_output_dir.mkdir(parents=True, exist_ok=True)

    log_path = worker_log_dir / "rip-cycle.log"
    with open(log_path, "a", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            ["bash", cfg["rip_cycle_script"], worker_id, device,
             str(worker_log_dir)],
            cwd=str(worker_log_dir),
            env=worker_env(worker_id, device, worker_log_dir,
                           worker_output_dir),
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    # Verify the child survived briefly; instant-death workers used
    # to report "started" and leave a stale pid behind.
    verify_seconds = float(os.environ.get(
        "RIP_WORKER_START_VERIFY_SECONDS", "0.5"))
    deadline = time.monotonic() + verify_seconds
    while time.monotonic() < deadline and proc.poll() is None:
        time.sleep(0.05)
    if proc.poll() is not None:
        status_file.write_text(json.dumps({
            "worker": worker_id, "status": "stopped",
            "device": device,
            "error": f"worker exited immediately (rc={proc.returncode})",
        }), encoding="utf-8")
        return {"error": f"worker '{worker_id}' exited immediately "
                         f"(rc={proc.returncode}); see {log_path}",
                "log_tail": _log_tail(log_path)}, 500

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
            found = {}
            if cfg["log_dir"].exists():
                for status_file in sorted(cfg["log_dir"].glob("*/.status.json")):
                    worker_id = status_file.parent.name
                    info = read_worker_info(
                        status_file, cfg["pid_dir"] / f"{worker_id}.pid")
                    if info:
                        found[worker_id] = info
            workers = []
            for slot in configured_slots(cfg):
                info = dict(found.pop(slot["worker"], {}))
                running = info.get("status") == "running"
                device = info.get("device") or slot["device"]
                workers.append({
                    **info,
                    "worker": slot["worker"],
                    "device": device,
                    "status": "running" if running else "stopped",
                    "configured": True,
                    "device_present": Path(device).exists(),
                    "startable": not running,
                })
            for worker_id, info in sorted(found.items()):
                running = info.get("status") == "running"
                device = info.get("device") or ""
                workers.append({
                    **info,
                    "worker": worker_id,
                    "device": device,
                    "status": "running" if running else "stopped",
                    "configured": False,
                    "device_present": bool(device and Path(device).exists()),
                    "startable": not running,
                })
            self.send_json({
                "workers": workers,
                "count": len(workers),
                "running": sum(1 for w in workers
                               if w["status"] == "running"),
                "control": {"status": "running", "pid": os.getpid()},
            })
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
            slot = slot_for(worker_id, cfg)
            if slot is None:
                self.send_json(
                    {"error": f"unknown worker '{worker_id}'; configured: "
                              + ", ".join(
                                  x["worker"]
                                  for x in configured_slots(cfg))}, 400)
                return
            port = int(data.get("port", 5001))
            device = str(data.get("device") or slot["device"])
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
            slot = slot_for(worker_id, cfg)
            port = int(data.get("port", 5001))
            device = str(data.get("device")
                         or (slot or {}).get("device")
                         or cfg["default_device"])
            stopped = stop_worker_process(worker_id, cfg)
            if stopped.get("action") == "stop_timeout":
                self.send_json(stopped, 409)
                return
            try:
                payload, code = start_worker_process(worker_id, device, port, cfg)
                payload["action"] = "restarted"
                self.send_json(payload, 200 if code == 201 else code)
            except OSError as exc:
                self.send_json({"error": str(exc)}, 500)
            return

        if self.path == "/api/workers/clear-guard":
            worker_id = data.get("worker")
            if not isinstance(worker_id, str) or not WORKER_ID_RE.match(worker_id):
                self.send_json({"error": "missing or invalid worker id"}, 400)
                return
            # Retry disc clears BOTH guards: completed and failed.
            # A failed disc is guarded until removed or retried
            # here, so it cannot loop on restart (Dec 30 2026).
            cleared = False
            try:
                for name in ("last-disc-token", "failed-disc-token"):
                    try:
                        (cfg["log_dir"] / worker_id / name).unlink()
                        cleared = True
                    except FileNotFoundError:
                        pass
            except OSError as exc:
                self.send_json({"error": str(exc)}, 500)
                return
            self.send_json({"worker": worker_id,
                            "action": "guard-cleared",
                            "cleared": cleared})
            return

        if self.path == "/api/drives/eject":
            device = str(data.get("device") or "")
            if not DEVICE_RE.match(device):
                self.send_json({"error": "invalid device"}, 400)
                return
            try:
                proc = subprocess.run(
                    ["eject", device], capture_output=True, text=True,
                    timeout=15)
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.send_json({"error": str(exc)}, 500)
                return
            if proc.returncode != 0:
                self.send_json(
                    {"error": (proc.stderr or proc.stdout
                               or "eject failed").strip()}, 500)
                return
            self.send_json({"device": device, "action": "ejected"})
            return

        self.send_json({"error": "not found"}, 404)


def main():
    parser = argparse.ArgumentParser(description="Worker Control Service")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKER_CONTROL_PORT", "8000")))
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port),
                                 ControlHandler)
    print(f"Worker Control API listening on {args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
