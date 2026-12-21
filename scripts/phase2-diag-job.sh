#!/usr/bin/env bash
# Diagnose a failed transcode job: probe data, ffmpeg log tail,
# container memory, and whether Jellyfin/GPU contention is visible.
set -uo pipefail
CONTAINER="${CONTAINER:-ripper-service}"
JOB_ID="${1:?usage: phase2-diag-job.sh <job-id>}"
docker exec -i "$CONTAINER" python3 - "$JOB_ID" <<'PY'
import json, sqlite3, subprocess, sys
conn = sqlite3.connect("/data/station.db"); conn.row_factory = sqlite3.Row
row = conn.execute("SELECT * FROM jobs WHERE id=?", (sys.argv[1],)).fetchone()
if not row:
    print("no such job"); raise SystemExit
print(f"status={row['status']} kind={row['kind']}/{row['cls']} attempts={row['attempts']}")
print("src:", row["path"])
print("info:", row["info"])
out = subprocess.run(["ffprobe","-v","error","-show_entries",
    "stream=codec_type,codec_name,profile,width,height,field_order,channels",
    "-of","compact", row["path"]], capture_output=True, text=True)
print(out.stdout or out.stderr)
PY
echo "--- ffmpeg log tail ---"
docker exec "$CONTAINER" sh -c "tail -30 /data/logs/job-${JOB_ID}.log"
echo "--- memory / disk ---"
docker exec "$CONTAINER" sh -c 'free -m; df -h /data /mnt/jellyfin | tail -2'
echo "--- other ffmpeg / GPU users ---"
docker ps --format '{{.Names}} {{.Status}}' | head -20
pgrep -a ffmpeg || echo "no host ffmpeg"
