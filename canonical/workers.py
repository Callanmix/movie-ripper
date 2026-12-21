"""Configured rip-worker slots.

The Ripper page must always list the workers that *can* be started,
even when none are running and no status files exist yet. Slots come
from $RIP_WORKERS ("ripper-1:/dev/sr0,ripper-2:/dev/sr1"); the
default matches the two drives mapped in docker-compose.yml.
app/control-service.py carries the same parser (it runs standalone).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

WORKER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
DEVICE_RE = re.compile(r"^/dev/sr\d+$")

DEFAULT_SLOTS = (("ripper-1", "/dev/sr0"), ("ripper-2", "/dev/sr1"))


def parse_slots(spec: str | None) -> list[dict]:
    slots: list[dict] = []
    seen: set[str] = set()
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


def configured_slots(env: dict | None = None) -> list[dict]:
    env = os.environ if env is None else env
    slots = parse_slots(env.get("RIP_WORKERS"))
    if slots:
        return slots
    first_device = env.get("RIP_DEVICE") or DEFAULT_SLOTS[0][1]
    slots = [{"worker": DEFAULT_SLOTS[0][0], "device": first_device}]
    if first_device != DEFAULT_SLOTS[1][1]:
        slots.append({"worker": DEFAULT_SLOTS[1][0],
                      "device": DEFAULT_SLOTS[1][1]})
    return slots


def merge_worker_status(slots: list[dict], live: list[dict],
                        device_exists=Path.exists) -> list[dict]:
    """Configured slots first (always startable/listed), then any
    extra workers the control service found status files for."""
    by_name = {}
    for entry in live or []:
        name = entry.get("worker") or entry.get("name") or entry.get("id")
        if name and name != "control-daemon":
            by_name[name] = entry
    merged: list[dict] = []
    for slot in slots:
        entry = dict(by_name.pop(slot["worker"], {}))
        running = (entry.get("status") or entry.get("state")) == "running"
        device = entry.get("device") or slot["device"]
        merged.append({
            **entry,
            "worker": slot["worker"],
            "device": device,
            "status": "running" if running else "stopped",
            "configured": True,
            "device_present": bool(device_exists(Path(device))),
            "startable": not running,
        })
    for name, entry in sorted(by_name.items()):
        running = (entry.get("status") or entry.get("state")) == "running"
        device = entry.get("device") or ""
        merged.append({
            **entry,
            "worker": name,
            "device": device,
            "status": "running" if running else "stopped",
            "configured": False,
            "device_present": bool(device and device_exists(Path(device))),
            "startable": not running,
        })
    return merged
