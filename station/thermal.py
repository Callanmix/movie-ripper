"""CPU/GPU temperature, read from the kernel's hwmon sensors."""
import glob
import os

# k10temp/zenpower = AMD CPU, coretemp = Intel CPU, amdgpu = Radeon graphics.
# On a Ryzen APU the CPU and the video encoder share one die, so any is fine.
SENSORS = {"k10temp", "zenpower", "coretemp", "amdgpu"}


def _read_milli(path):
    with open(path) as fh:
        value = float(fh.read().strip())
    return value / 1000.0 if value > 1000 else value


def read_temp(override=None):
    """Hottest relevant sensor in degrees C, or None if nothing is readable."""
    if override:
        try:
            return _read_milli(override)
        except (OSError, ValueError):
            return None
    best = None
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(os.path.join(d, "name")) as fh:
                name = fh.read().strip()
        except OSError:
            continue
        if name not in SENSORS:
            continue
        for f in glob.glob(os.path.join(d, "temp*_input")):
            try:
                t = _read_milli(f)
            except (OSError, ValueError):
                continue
            if 0 < t < 150 and (best is None or t > best):
                best = t
    return best
