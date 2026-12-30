#!/usr/bin/env bash
# Morning-after report for a transcode tranche: counts, sizes, temps,
# failures, free space. Report only, never encodes or swaps.
set -uo pipefail
CONTAINER="${CONTAINER:-ripper-service}"

docker exec -i "$CONTAINER" python3 - <<'PY'
import sqlite3
conn = sqlite3.connect("/data/station.db"); conn.row_factory = sqlite3.Row
print("== by status/kind/cls ==")
for r in conn.execute(
        "SELECT status, kind, cls, COUNT(*) n, "
        "SUM(size_bytes)/1e9 in_gb, SUM(out_size)/1e9 out_gb, "
        "MAX(peak_temp) peak FROM jobs GROUP BY status, kind, cls "
        "ORDER BY status, kind, cls"):
    print(f"{r['status']:8} {r['kind']}/{r['cls']:6} n={r['n']:5} "
          f"in={r['in_gb'] or 0:8.1f}GB out={r['out_gb'] or 0:8.1f}GB "
          f"peak={r['peak']}")
done = conn.execute(
    "SELECT COUNT(*) n, SUM(size_bytes)/1e9 i, SUM(out_size)/1e9 o, "
    "SUM(active_seconds)/3600 h FROM jobs WHERE status='done'").fetchone()
print(f"done total: n={done['n']} {done['i'] or 0:.1f}GB -> "
      f"{done['o'] or 0:.1f}GB, {done['h'] or 0:.1f} encode-hours")
print("== failures / no_gain (latest 20) ==")
for r in conn.execute(
        "SELECT id, kind, cls, status, peak_temp, error, path FROM jobs "
        "WHERE status IN ('failed','no_gain') "
        "ORDER BY finished_at DESC LIMIT 20"):
    print(f"id={r['id']} {r['kind']}/{r['cls']} {r['status']} "
          f"peak={r['peak_temp']} {r['path']}")
    print(f"    {r['error']}")
run = conn.execute(
    "SELECT id, kind, cls, progress, speed, path FROM jobs "
    "WHERE status='running'").fetchall()
for r in run:
    print(f"running: id={r['id']} {r['kind']}/{r['cls']} "
          f"{r['progress']:.1f}% speed={r['speed']} {r['path']}")
PY
df -h /mnt/jellyfin | tail -1
docker exec "$CONTAINER" sh -c 'test -f /data/PAUSE && echo QUEUE_PAUSED || echo QUEUE_NOT_PAUSED'
