#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
find_optical_drive() {
  local d
  if [[ -n "${RIP_DEVICE:-}" ]]; then
    printf '%s\n' "$RIP_DEVICE"
    return 0
  fi

  for d in /dev/sr* /dev/cdrom /dev/dvd /dev/hdc /dev/hdd /dev/scd*; do
    [[ -e "$d" ]] || continue
    if dvd+rw-mediainfo "$d" >/dev/null 2>&1; then
      printf '%s\n' "$d"
      return 0
    fi
  done

  for d in /dev/sr* /dev/cdrom /dev/dvd /dev/hdc /dev/hdd /dev/scd*; do
    [[ -e "$d" ]] || continue
    printf '%s\n' "$d"
    return 0
  done

  printf '%s\n' "/dev/sr0"
}
DEVICE="${RIP_DEVICE:-$(find_optical_drive)}"
CONTAINER="${MAKEMKV_CONTAINER_NAME:-makemkv}"
CONTAINER_DISC_PATH="${MAKEMKV_DISC_PATH:-dev:${DEVICE}}"
MAKEMKV_TIMEOUT_SECONDS="${MAKEMKV_TIMEOUT_SECONDS:-300}"
MAKEMKV_TIMEOUT_KILL_AFTER="${MAKEMKV_TIMEOUT_KILL_AFTER:-5}"
MIN_TITLE_LENGTH_SECONDS=70
# Must match the dir rip-once-core searches for title-manifest-*.json
LOG_DIR="${MOVIE_RIPPER_LOG_DIR:-$SCRIPT_DIR/logs}"
OUTPUT_DIR="$SCRIPT_DIR/output"
STAMP="$(date +%Y%m%d_%H%M%S)"
REPORT="$LOG_DIR/title-inventory-$STAMP.txt"
MANIFEST="$LOG_DIR/title-manifest-$STAMP.json"
DISC_ID="$(blkid -o value -s UUID "$DEVICE" 2>/dev/null || echo "unknown-$STAMP")"
DISC_LABEL="$(blkid -o value -s LABEL "$DEVICE" 2>/dev/null | grep -v '^data$' | head -n 1 || true)"
[[ -z "$DISC_LABEL" ]] && DISC_LABEL="Unknown_${STAMP}"

mkdir -p "$LOG_DIR" "$OUTPUT_DIR"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker is required" >&2
  exit 1
fi

if ! docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "ERROR: container '$CONTAINER' is not running" >&2
  exit 1
fi

log() {
  echo "[INSPECT $(date '+%Y-%m-%d %H:%M:%S')] $1"
}

cleanup_timedout_makemkv() {
    # Exact device boundary only; never on an empty/mismatched pin
    # (makemkv is shared across workers).
    [[ -n "${DEVICE:-}" ]] || return 0
    if [[ -n "${MAKEMKV_DISC_PATH:-}" && "$MAKEMKV_DISC_PATH" != "dev:$DEVICE" ]]; then
        return 0
    fi
    local pattern="makemkvcon.*dev:${DEVICE}( |$)"
    docker exec "$CONTAINER" pkill -9 -f "$pattern" >/dev/null 2>&1 || true
}

case "$DEVICE" in
  /dev/sr*) : ;;
  *)
    echo "ERROR: unsupported device path '$DEVICE'" >&2
    exit 1
    ;;
esac

log "Inspecting disc on $DEVICE"

if ! docker exec -e HOME=/config "$CONTAINER" timeout -k "$MAKEMKV_TIMEOUT_KILL_AFTER" "$MAKEMKV_TIMEOUT_SECONDS" \
        /opt/makemkv/bin/makemkvcon -r --noscan --robot --progress=-1 --minlength="$MIN_TITLE_LENGTH_SECONDS" info "$CONTAINER_DISC_PATH" \
        | tee "$REPORT"; then
    rc=${PIPESTATUS[0]}
    # 143 = timeout's SIGTERM reached makemkvcon (Dec 30 RoboCop:
    # hung on a read timeout, exit 143, orphan cleanup skipped).
    if [[ "$rc" -eq 124 || "$rc" -eq 137 || "$rc" -eq 143 ]]; then
        log "⚠️ MakeMKV inspect timed out; cleaning targeted orphan process"
        cleanup_timedout_makemkv
    fi
    exit "$rc"
fi

python3 - "$REPORT" "$MANIFEST" "$DISC_ID" "$DISC_LABEL" "$DEVICE" <<'PY'
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

report_path = Path(sys.argv[1])
manifest_path = Path(sys.argv[2])
disc_id = sys.argv[3]
disc_label = sys.argv[4]
disc_device = sys.argv[5]

titles = {}

def title_row(idx: int):
    if idx not in titles:
        titles[idx] = {
            "index": idx,
            "chapters": 0,
            "duration": "unknown",
            "size": "unknown",
            "size_bytes": 0,
            "output_filename": "unknown",
            "audio_tracks": 0,
            "audio_channels": "",
            "audio_languages": "",
        }
    return titles[idx]

audio_seen = set()

for raw in report_path.read_text(encoding="utf-8", errors="replace").splitlines():
    if raw.startswith("TINFO:"):
        parts = next(csv.reader([raw[6:]]))
        if len(parts) < 4:
            continue
        try:
            idx = int(parts[0])
            code = int(parts[1])
        except ValueError:
            continue
        value = parts[3].strip()
        row = title_row(idx)
        if code == 8:
            try:
                row["chapters"] = int(value)
            except ValueError:
                row["chapters"] = 0
        elif code == 9:
            row["duration"] = value or "unknown"
        elif code == 10:
            row["size"] = value or "unknown"
        elif code == 11:
            row["size_bytes"] = int(value) if value.isdigit() else 0
        elif code == 27:
            row["output_filename"] = value or "unknown"
    elif raw.startswith("SINFO:"):
        parts = next(csv.reader([raw[6:]]))
        if len(parts) < 5:
            continue
        try:
            idx = int(parts[0])
            stream_idx = int(parts[1])
            code = int(parts[2])
        except ValueError:
            continue
        value = parts[4].strip()
        row = title_row(idx)
        if code == 1 and value.lower() == "audio":
            key = (idx, stream_idx)
            if key not in audio_seen:
                audio_seen.add(key)
                row["audio_tracks"] += 1
        elif code == 2 and value:
            row["audio_channels"] = f"{row['audio_channels']}|{value}".strip("|")
        elif code == 3 and value:
            row["audio_languages"] = f"{row['audio_languages']}|{value}".strip("|")

manifest = {
    "disc_id": disc_id,
    "disc_label": disc_label,
    "disc_device": disc_device,
    "inventory_file": str(report_path),
    "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "titles": [titles[i] for i in sorted(titles)],
}

manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY

log "Inventory saved to $REPORT"
log "Manifest saved to $MANIFEST"

printf 'Inventory saved: %s\n' "$REPORT"
printf 'Manifest saved: %s\n' "$MANIFEST"
