#!/usr/bin/env python3
"""Fail closed when selected MakeMKV title estimates exceed safe free space."""
import json
import shutil
import sys
from pathlib import Path

GIB = 1024 ** 3

def fail(message):
    print(f"Capacity preflight BLOCKED: {message}", file=sys.stderr)
    raise SystemExit(1)

def duration_seconds(value):
    try:
        parts = [int(part) for part in str(value).split(":")]
        seconds = 0
        for part in parts:
            seconds = seconds * 60 + part
        return seconds
    except (TypeError, ValueError):
        return None

if len(sys.argv) != 5:
    fail("usage: preflight-capacity.py <manifest> <all|indices> <output-dir> <min-seconds>")

manifest_path, target, output_dir, min_seconds_text = sys.argv[1:5]
try:
    minimum_seconds = int(min_seconds_text)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    titles = manifest.get("titles", [])
except Exception as exc:
    fail(f"cannot read title manifest: {exc}")

if not titles:
    fail("manifest contains no titles")

if target == "all":
    selected = titles
else:
    try:
        requested = {int(item.strip()) for item in target.split(",") if item.strip()}
        by_index = {int(row["index"]): row for row in titles if "index" in row}
    except (TypeError, ValueError, KeyError) as exc:
        fail(f"invalid title selection: {exc}")
    missing = requested - set(by_index)
    if missing:
        fail(f"requested title indices are absent from manifest: {sorted(missing)}")
    selected = [by_index[index] for index in sorted(requested)]

selected = [row for row in selected
            if (duration_seconds(row.get("duration")) or 0) >= minimum_seconds]
if not selected:
    fail("no selected titles meet the configured minimum length")

sizes = []
for row in selected:
    try:
        size = int(row.get("size_bytes") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0:
        fail(f"title {row.get('index', '?')} has no usable size estimate")
    sizes.append(size)

estimated = sum(sizes)
try:
    usage = shutil.disk_usage(output_dir)
except OSError as exc:
    fail(f"cannot check output filesystem: {exc}")

reserve = max(50 * GIB, int(usage.total * 0.05))
required = int(estimated * 1.10) + reserve
print(
    "Capacity preflight: "
    f"{len(selected)} selected titles, estimated {estimated / GIB:.1f} GiB, "
    f"free {usage.free / GIB:.1f} GiB, reserve {reserve / GIB:.1f} GiB, "
    f"required {required / GIB:.1f} GiB."
)

if usage.free < required:
    fail(
        f"estimated output plus 10% margin and reserve requires "
        f"{required / GIB:.1f} GiB; only {usage.free / GIB:.1f} GiB is free"
    )

print("Capacity preflight passed.")
