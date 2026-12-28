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
timeout --signal=TERM --kill-after=30s "${AUDIO_RIP_TIMEOUT:-7200}" \
  docker exec -e HOME=/home/cd-ripper -e XDG_CONFIG_HOME=/home/cd-ripper/.config -e PYTHONUNBUFFERED=1 "$CONTAINER" whipper cd -d "$DEVICE" rip --offset 0 --unknown --max-retries "${AUDIO_RIP_MAX_RETRIES:-3}" --keep-going --output-directory /music --cover-art embed </dev/null 2>&1 | tee -a "$LOG_FILE"
rc=${PIPESTATUS[0]}
set -e
python3 - "$RUN_DIR/rip-summary.json" "$RUN_DIR/skipped-tracks.txt" "$LOG_FILE" "$rc" <<'PY'
import json
import re
import sys
summary_path, skipped_path, log_path, rc_text = sys.argv[1:5]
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
        "reason": ("partial_success" if skipped and rc == 0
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