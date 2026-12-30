#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# -lt 2 ]]; then
  echo "usage: rip-audio-cd.sh DEVICE RUN_DIR" >&2
  exit 2
fi
DEVICE="$1"
RUN_DIR="$2"
CONTAINER="${AUDIO_CD_CONTAINER:-whipper-audio}"
LOG_FILE="$RUN_DIR/rip.log"
set +e
# P0: bound the rip (a hung whipper used to sit forever holding the
# drive). timeout kills the docker-exec client; rip-cycle then kills
# this device's whipper inside the shared container. </dev/null so
# whipper can never block waiting on a prompt nobody can answer.
#
# Stall watchdog (Dec 30 2026: both slim drives sat at 0 CPU on
# track 1 until the 2h timeout, twice): if rip.log stops growing
# for AUDIO_STALL_SECONDS, the drive is not delivering audio data.
# Kill the docker-exec client for THIS device only, mark the run
# audio_stall, and let rip-cycle eject + failed-guard the disc.
# A scratched disc in secure mode still prints retry/progress
# lines, so log growth is the liveness signal; 600s of silence is
# a wedge, not slow ripping.
STALL_MARKER="$RUN_DIR/.audio-stalled"
rm -f "$STALL_MARKER"
(
  stall_limit="${AUDIO_STALL_SECONDS:-600}"
  last_size=-1
  stale=0
  while true; do
    sleep 30
    size="$(stat -c %s "$LOG_FILE" 2>/dev/null || echo 0)"
    if [[ "$size" != "$last_size" ]]; then
      last_size="$size"
      stale=0
    else
      stale=$((stale + 30))
    fi
    if (( stale >= stall_limit )); then
      echo "Audio rip stalled: no rip.log progress for ${stall_limit}s on $DEVICE; stopping instead of waiting for the full timeout" >> "$LOG_FILE"
      : > "$STALL_MARKER"
      pkill -TERM -f "^docker exec .*whipper cd -d ${DEVICE}( |$)" >/dev/null 2>&1 || true
      sleep 5
      pkill -KILL -f "^docker exec .*whipper cd -d ${DEVICE}( |$)" >/dev/null 2>&1 || true
      break
    fi
  done
) &
watchdog_pid=$!
timeout --signal=TERM --kill-after=30s "${AUDIO_RIP_TIMEOUT:-7200}" \
  docker exec -e HOME=/home/cd-ripper -e XDG_CONFIG_HOME=/home/cd-ripper/.config -e PYTHONUNBUFFERED=1 "$CONTAINER" whipper cd -d "$DEVICE" rip --offset 0 --unknown --max-retries "${AUDIO_RIP_MAX_RETRIES:-3}" --keep-going --output-directory /music --cover-art embed </dev/null 2>&1 | tee -a "$LOG_FILE"
rc=${PIPESTATUS[0]}
kill "$watchdog_pid" >/dev/null 2>&1 || true
wait "$watchdog_pid" 2>/dev/null || true
if [[ -f "$STALL_MARKER" && $rc -eq 0 ]]; then
  rc=124
fi
set -e
python3 - "$RUN_DIR/rip-summary.json" "$RUN_DIR/skipped-tracks.txt" "$LOG_FILE" "$rc" "$STALL_MARKER" <<'PY'
import json
import re
import sys
summary_path, skipped_path, log_path, rc_text = sys.argv[1:5]
stalled = len(sys.argv) > 5 and __import__("os").path.exists(sys.argv[5])
rc = int(rc_text)
log_text = open(log_path, encoding="utf-8", errors="replace").read()
skipped = [
    {"track": int(track), "attempts": int(attempts)}
    for track, attempts in re.findall(r"giving up on track (\d+) after (\d+) times", log_text)
]
if skipped:
    heading = ("Whipper skipped these tracks after exhausting retries:"
               if rc == 0 else "Whipper could not rip these tracks before the command failed:")
    lines = [heading]
    lines.extend(f"Track {item['track']:02d}: {item['attempts']} attempts" for item in skipped)
else:
    lines = ["No tracks were skipped."]
with open(skipped_path, "w", encoding="utf-8") as stream:
    stream.write("\n".join(lines) + "\n")
with open(summary_path, "w", encoding="utf-8") as stream:
    json.dump({
        "reason": ("audio_stall" if stalled
                   else "partial_success" if skipped and rc == 0
                   else "ok" if rc == 0 else f"whipper_exit_{rc}"),
        "titles_saved": None,
        "titles_failed": len(skipped),
        "skipped_tracks": skipped,
        "read_error_lines": 0,
        "tray_open_lines": 0,
        "makemkv_rc": None,
        "rip_tool": "whipper",
    }, stream, indent=2)
    stream.write("\n")
PY
if (( rc == 0 )); then
  if ! python3 "$SCRIPT_DIR/lib/tag-unknown-audio-rip.py" "$RUN_DIR" "${AUDIO_MUSIC_ROOT:-/mnt/jellyfin/Media/Music}" "$CONTAINER"; then
    echo "Warning: audio organization or Opus encoding failed; original FLAC files were retained where conversion had not committed" >&2
    python3 - "$RUN_DIR/rip-summary.json" <<'PY'
import json
import sys
path = sys.argv[1]
with open(path, encoding="utf-8") as stream:
    summary = json.load(stream)
summary["reason"] = "audio_postprocess_failed"
with open(path, "w", encoding="utf-8") as stream:
    json.dump(summary, stream, indent=2)
    stream.write("\n")
PY
    rc=1
  fi
fi

exit "$rc"