#!/usr/bin/env bash
# One-file transcode test per class, queue stays PAUSED.
# No argument: list a representative candidate per class.
# With a job id: encode only that job (worker --job-id ignores
# PAUSE/window), then report the job row and output streams.
set -uo pipefail
CONTAINER="${CONTAINER:-ripper-service}"

docker exec "$CONTAINER" sh -c 'test -f /data/PAUSE && echo QUEUE_PAUSED || echo QUEUE_NOT_PAUSED'

if [[ $# -eq 0 ]]; then
  docker exec -i "$CONTAINER" python3 - <<'PY'
import json, sqlite3
conn = sqlite3.connect("/data/station.db"); conn.row_factory = sqlite3.Row
for kind, cls, target in [("feature","bluray",7200),("feature","dvd",6000),
                          ("extra","bluray",420),("extra","dvd",420)]:
    row = conn.execute(
        "SELECT * FROM jobs WHERE kind=? AND cls=? AND status='queued' "
        "ORDER BY ABS(duration-?) LIMIT 1", (kind, cls, target)).fetchone()
    if not row:
        print(f"{kind}/{cls}: no queued candidate"); continue
    info = json.loads(row["info"] or "{}")
    audio = ", ".join(f"{a.get('codec')}/{a.get('channels')}ch/{a.get('lang') or '?'}"
                      f"{' ['+a['title']+']' if a.get('title') else ''}"
                      for a in info.get("audio", []))
    print(f"{kind}/{cls}: id={row['id']} {row['duration']/60:.0f}min "
          f"{row['size_bytes']/1e9:.2f}GB {row['path']}")
    print(f"    audio: {audio or 'none'}  subs={info.get('n_sub')}")
PY
  echo "Run one with: phase2-test-one.sh <job-id>"
  exit 0
fi

JOB_ID="$1"
docker exec "$CONTAINER" python3 -m station --config /app/config.toml \
  worker --job-id "$JOB_ID"
echo "--- job row + output ---"
docker exec -i "$CONTAINER" python3 - "$JOB_ID" <<'PY'
import json, sqlite3, subprocess, sys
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
