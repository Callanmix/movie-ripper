"""Small helpers shared by the worker, dashboard and swap tools."""
import datetime
import os


def in_window(cfg, when=None):
    """True if encoding is allowed right now under the nightly schedule."""
    s = cfg["schedule"]
    if not s.get("enforce", True):
        return True
    start, end = float(s["window_start"]), float(s["window_end"])
    if start == end:
        return True
    when = when or datetime.datetime.now()
    h = when.hour + when.minute / 60.0
    if start < end:
        return start <= h < end
    return h >= start or h < end


def window_hours(cfg):
    s = cfg["schedule"]
    if not s.get("enforce", True):
        return 24.0
    span = (float(s["window_end"]) - float(s["window_start"])) % 24
    return span or 24.0


def mirror(cfg, src, root):
    """Where `src` lands under `root`, keeping its path relative to media_root."""
    rel = os.path.relpath(src, cfg["paths"]["media_root"])
    if rel.startswith(".."):
        rel = src.lstrip("/")
    return os.path.join(root, rel)


def human_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
