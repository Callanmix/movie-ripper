#!/usr/bin/env bash
# Report-only: job row + output streams for one job. Never encodes.
# Use when a test finished server-side but the ssh/VPN session dropped
# before the result reached the laptop.
set -uo pipefail
CONTAINER="${CONTAINER:-ripper-service}"
JOB_ID="${1:?usage: phase2-report-job.sh <job-id>}"

docker exec -i "$CONTAINER" python3 - "$JOB_ID" <<'PY'
import sqlite3, subprocess, sys
conn = sqlite3.connect("/data/station.db"); conn.row_factory = sqlite3.Row
row = conn.execute("SELECT * FROM jobs WHERE id=?", (sys.argv[1],)).fetchone()
if not row:
    print("no such job"); raise SystemExit
print(f"status={row['status']} kind={row['kind']}/{row['cls']} "
      f"in={row['size_bytes']/1e9:.2f}GB "
      f"out={(row['out_size'] or 0)/1e9:.2f}GB "
      f"peak_temp={row['peak_temp']} error={row['error']}")
print("src:", row["path"]); print("out:", row["out_path"])
if row["status"] == "done" and row["out_path"]:
    out = subprocess.run(["ffprobe","-v","error","-show_entries",
        "stream=codec_type,codec_name,channels,width,height:stream_tags=language,title",
        "-of","compact", row["out_path"]], capture_output=True, text=True)
    print(out.stdout or out.stderr)
PY
docker exec "$CONTAINER" sh -c 'test -f /data/PAUSE && echo QUEUE_STILL_PAUSED || echo QUEUE_NOT_PAUSED'
