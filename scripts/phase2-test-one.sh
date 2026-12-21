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
    rows = conn.execute(
        "SELECT * FROM jobs WHERE kind=? AND cls=? AND status='queued'",
        (kind, cls)).fetchall()
    def score(row):
        # Prefer a test that exercises the audio policy: surround main,
        # a commentary track, several tracks to keep/drop. Duration
        # closeness to the target only breaks ties.
        audio = json.loads(row["info"] or "{}").get("audio", [])
        pts = 0
        if any((a.get("channels") or 0) >= 6 for a in audio): pts += 4
        if any("commentary" in (a.get("title") or "").lower() for a in audio): pts += 4
        if len(audio) >= 3: pts += 2
        if any(a.get("codec") in ("truehd", "dts") for a in audio): pts += 2
        return (pts, -abs((row["duration"] or 0) - target) / 3600)
    row = max(rows, key=score) if rows else None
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
if docker exec "$CONTAINER" sh -c 'pgrep -x ffmpeg >/dev/null'; then
  echo "An ffmpeg encode is already running in $CONTAINER - not starting another."
  echo "If it is a frozen leftover test, Ctrl-C that terminal first, then retry."
  exit 1
fi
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
