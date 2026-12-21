"""Phase 4 drive manager: discovery, registry, worker mapping.

Optical drives are discovered from sysfs + /dev/disk/by-id so a
plugged-in drive appears without a container recreate (compose
binds /dev and grants sr/sg cgroup rules). Identity is the stable
by-id name when available, else vendor+model+serial from sysfs.
The registry lives in the canonical DB (drives table); mapped
slots are exported to drive-registry.json next to the DB, which
the worker control service merges with its static RIP_WORKERS.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .db import utcnow

MAX_WORKERS = 4
DEVICE_RE = re.compile(r"^/dev/sr\d+$")
WORKER_RE = re.compile(r"^ripper-\d+$")


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def discover_drives(dev_root="/dev", sys_root="/sys") -> list[dict]:
    """List present optical drives with stable identity."""
    dev_root, sys_root = Path(dev_root), Path(sys_root)
    by_id: dict[str, str] = {}
    by_id_dir = dev_root / "disk" / "by-id"
    if by_id_dir.is_dir():
        for link in sorted(by_id_dir.iterdir()):
            try:
                target = os.path.basename(os.readlink(link))
            except OSError:
                continue
            if re.fullmatch(r"sr\d+", target):
                # Prefer usb-... identities (carry serial) over ata/scsi.
                if target not in by_id or link.name.startswith("usb-"):
                    by_id[target] = link.name
    drives = []
    block = sys_root / "class" / "block"
    names = sorted(p.name for p in block.glob("sr*")) if block.is_dir() \
        else sorted(p.name for p in dev_root.glob("sr*"))
    for name in names:
        if not re.fullmatch(r"sr\d+", name):
            continue
        device = f"/dev/{name}"
        dev_dir = block / name / "device"
        vendor = _read(dev_dir / "vendor")
        model = _read(dev_dir / "model")
        sg = ""
        sg_dir = dev_dir / "scsi_generic"
        if sg_dir.is_dir():
            sgs = sorted(p.name for p in sg_dir.iterdir())
            if sgs:
                sg = f"/dev/{sgs[0]}"
        identity = by_id.get(name) or ":".join(
            x for x in (vendor, model, name) if x) or name
        drives.append({
            "identity": identity,
            "device_path": device,
            "sg_path": sg or None,
            "vendor": vendor,
            "model": model,
            "label_hint": " ".join(x for x in (vendor, model) if x),
            "present": (dev_root / name).exists(),
        })
    return drives


def sync_registry(con, discovered: list[dict] | None = None,
                  auto_map: bool = True) -> list[dict]:
    """Upsert discovered drives, mark vanished ones missing,
    auto-map unmapped present drives to the next free ripper-N."""
    discovered = discover_drives() if discovered is None else discovered
    now = utcnow()
    seen = set()
    for d in discovered:
        seen.add(d["identity"])
        con.execute(
            "INSERT INTO drives (identity, label, device_path, sg_path,"
            " status, first_seen_at, last_seen_at, raw_json)"
            " VALUES (?,?,?,?, 'present', ?, ?, ?)"
            " ON CONFLICT(identity) DO UPDATE SET"
            " device_path=excluded.device_path,"
            " sg_path=excluded.sg_path, status='present',"
            " last_seen_at=excluded.last_seen_at,"
            " raw_json=excluded.raw_json",
            (d["identity"], d.get("label_hint") or None,
             d["device_path"], d.get("sg_path"), now, now,
             json.dumps({k: d.get(k) for k in
                         ("vendor", "model", "present")})))
    for row in con.execute(
            "SELECT identity FROM drives WHERE status='present'"):
        if row[0] not in seen:
            con.execute(
                "UPDATE drives SET status='missing' WHERE identity=?",
                (row[0],))
    if auto_map:
        used = {r[0] for r in con.execute(
            "SELECT mapped_worker FROM drives"
            " WHERE mapped_worker IS NOT NULL")}
        for row in con.execute(
                "SELECT identity FROM drives WHERE status='present'"
                " AND mapped_worker IS NULL ORDER BY device_path"):
            for n in range(1, MAX_WORKERS + 1):
                worker = f"ripper-{n}"
                if worker not in used:
                    con.execute(
                        "UPDATE drives SET mapped_worker=?"
                        " WHERE identity=?", (worker, row[0]))
                    used.add(worker)
                    break
    con.commit()
    return list_drives(con)


def list_drives(con) -> list[dict]:
    rows = con.execute(
        "SELECT identity, label, device_path, sg_path, mapped_worker,"
        " status, first_seen_at, last_seen_at FROM drives"
        " ORDER BY status='present' DESC, device_path").fetchall()
    keys = ("identity", "label", "device_path", "sg_path",
            "mapped_worker", "status", "first_seen_at", "last_seen_at")
    return [dict(zip(keys, r)) for r in rows]


def map_drive(con, identity: str, worker: str | None,
              label: str | None = None) -> dict:
    if worker is not None and not WORKER_RE.match(worker):
        raise ValueError(f"worker must look like ripper-N, got {worker!r}")
    row = con.execute("SELECT identity FROM drives WHERE identity=?",
                      (identity,)).fetchone()
    if row is None:
        raise ValueError(f"unknown drive identity: {identity}")
    if worker:
        con.execute(
            "UPDATE drives SET mapped_worker=NULL"
            " WHERE mapped_worker=? AND identity<>?", (worker, identity))
    con.execute(
        "UPDATE drives SET mapped_worker=?,"
        " label=COALESCE(?, label) WHERE identity=?",
        (worker, label, identity))
    con.commit()
    return next(d for d in list_drives(con)
                if d["identity"] == identity)


def registry_slots(drives: list[dict]) -> list[dict]:
    """Worker slots for present, mapped drives (control service)."""
    slots = []
    for d in drives:
        if (d["status"] == "present" and d.get("mapped_worker")
                and DEVICE_RE.match(d.get("device_path") or "")):
            slots.append({"worker": d["mapped_worker"],
                          "device": d["device_path"],
                          "identity": d["identity"]})
    return sorted(slots, key=lambda s: s["worker"])


def export_registry(con, db_path) -> Path:
    path = Path(db_path).parent / "drive-registry.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(
        {"slots": registry_slots(list_drives(con))}, indent=2))
    tmp.replace(path)
    return path
