#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RIP_ONCE_SCRIPT="${MOVIE_RIPPER_RIP_ONCE_SCRIPT:-$SCRIPT_DIR/rip-once-core.sh}"
NOTIFY_SCRIPT="${MOVIE_RIPPER_NOTIFY_SCRIPT:-$SCRIPT_DIR/notify-discord.sh}"
WORKER_ID="${MOVIE_RIPPER_WORKER_ID:-${MOVIE_RIPPER_WORKER_NAME:-default}}"
LOG_ROOT="${MOVIE_RIPPER_LOG_ROOT:-$ROOT_DIR/next/logs}"
LOG_DIR="${MOVIE_RIPPER_LOG_DIR:-$LOG_ROOT/${WORKER_ID:-default}}"
LOG_FILE="$LOG_DIR/rip-cycle.log"
STATUS_FILE="$LOG_DIR/worker-state.txt"
STATUS_JSON_FILE="$LOG_DIR/status.json"
RIP_CHILD_PID=""

mkdir -p "$LOG_DIR"
touch "$LOG_FILE" "$STATUS_FILE" "$STATUS_JSON_FILE"

handle_shutdown() {
  local reason="${1:-stopped}"
  local pid="${RIP_CHILD_PID:-}"

  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 1
    kill -9 "$pid" 2>/dev/null || true
  fi

  if [[ -n "${BASHPID:-}" ]]; then
    kill -- -$$ 2>/dev/null || true
  fi

  log "Worker shutdown requested (${reason})"
  set_status "$reason"
  exit 0
}

trap 'handle_shutdown "stopped"' INT TERM

set_status() {
  local state="$1"
  local now
  now="$(date -Iseconds)"
  python3 - "$STATUS_FILE" "$STATUS_JSON_FILE" "$state" "$now" <<'PY'
import json, sys
from pathlib import Path
status_path = Path(sys.argv[1])
json_path = Path(sys.argv[2])
state = sys.argv[3]
now = sys.argv[4]

payload = {}
if json_path.exists():
    try:
        payload = json.loads(json_path.read_text(encoding='utf-8'))
    except Exception:
        payload = {}

if not payload.get('started_at'):
    payload['started_at'] = now
if state in {'error', 'complete', 'pending_review', 'review', 'stopped'} and not payload.get('ended_at'):
    payload['ended_at'] = now
elif state in {'waiting', 'waiting-for-empty', 'ripping', 'copying', 'detected', 'inspecting', 'classifying', 'routing', 'starting'}:
    payload.pop('ended_at', None)

payload.update({
    'status': state,
    'phase': state,
    'state': state,
    'last_updated': now,
})

status_path.write_text(state + '\n', encoding='utf-8')
json_path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
PY
  echo "${state}" >> "$LOG_FILE"
}

log() {
  local tag="[RIP-CYCLE:${WORKER_ID}]"
  echo "${tag} $(date '+%Y-%m-%d %H:%M:%S') $1" | tee -a "$LOG_FILE"
}

notify() {
  local message="$1"
  if [[ -n "$WORKER_ID" && "$WORKER_ID" != "default" ]]; then
    message="[$WORKER_ID] $message"
  fi
  if [[ -f "$NOTIFY_SCRIPT" ]]; then
    bash "$NOTIFY_SCRIPT" "$message" >/dev/null 2>&1 || log "Failed to send Discord notification"
  else
    log "Notifier script not found at $NOTIFY_SCRIPT"
  fi
}

eject_disc() {
  if command -v eject >/dev/null 2>&1; then
    eject "$DEVICE" >/dev/null 2>&1 && return 0
  fi
  if command -v udisksctl >/dev/null 2>&1; then
    udisksctl power-off -b "$DEVICE" >/dev/null 2>&1 && return 0
  fi
  return 1
}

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
POLL_SECONDS="${RIP_POLL_SECONDS:-5}"
IDLE_REMINDER_1="${RIP_IDLE_REMINDER_1:-3600}"
IDLE_REMINDER_2="${RIP_IDLE_REMINDER_2:-10800}"
IDLE_REMINDER_3="${RIP_IDLE_REMINDER_3:-28800}"
IDLE_REMINDER_4="${RIP_IDLE_REMINDER_4:-86400}"

log "Watcher starting for worker=$WORKER_ID device=$DEVICE"
set_status "starting"

disc_present() {
  dvd+rw-mediainfo "$DEVICE" 2>/dev/null | grep -qi "Mounted Media"
}

disc_readable() {
  dd if="$DEVICE" bs=2048 count=1 of=/dev/null 2>/dev/null
}

disc_label() {
  blkid -o value -s LABEL "$DEVICE" 2>/dev/null | grep -v '^data$' | head -n 1 || true
}

disc_uuid() {
  blkid -o value -s UUID "$DEVICE" 2>/dev/null | head -n 1 || true
}

disc_token() {
  if ! disc_present; then
    echo ""
    return 0
  fi

  local uuid label
  uuid="$(disc_uuid)"
  label="$(disc_label)"
  if [[ -n "$uuid" ]]; then
    echo "$uuid"
    return 0
  fi
  if [[ -n "$label" ]]; then
    echo "$label"
    return 0
  fi
  dvd+rw-mediainfo "$DEVICE" 2>/dev/null | md5sum | cut -c1-16
}

disc_display_name() {
  local label uuid
  label="$(disc_label)"
  uuid="$(disc_uuid)"
  if [[ -n "$label" ]]; then
    echo "$label"
  elif [[ -n "$uuid" ]]; then
    echo "disc-$uuid"
  else
    echo "unknown-disc"
  fi
}

wait_for_disc() {
  local last_token="${1:-}"
  local idle_seconds=0
  local reminder_stage=0

  while true; do
    DEVICE="$(find_optical_drive)"
    token="$(disc_token)"
    if [[ -n "$token" && "$token" != "$last_token" ]]; then
      echo "$token"
      return 0
    fi

    set_status "waiting"
    log "Waiting for disc in $DEVICE (last_token=${last_token:-none})"

    sleep "$POLL_SECONDS"
    idle_seconds=$((idle_seconds + POLL_SECONDS))

    if [[ $reminder_stage -eq 0 && $idle_seconds -ge $IDLE_REMINDER_1 ]]; then
      notify "Reminder: Please insert a new DVD to rip."
      log "Idle reminder (1h) sent"
      reminder_stage=1
    elif [[ $reminder_stage -eq 1 && $idle_seconds -ge $IDLE_REMINDER_2 ]]; then
      notify "Reminder: Please insert a new DVD to rip."
      log "Idle reminder (3h) sent"
      reminder_stage=2
    elif [[ $reminder_stage -eq 2 && $idle_seconds -ge $IDLE_REMINDER_3 ]]; then
      notify "Reminder: Please insert a new DVD to rip."
      log "Idle reminder (8h) sent"
      reminder_stage=3
    elif [[ $reminder_stage -eq 3 && $idle_seconds -ge $IDLE_REMINDER_4 ]]; then
      notify "Reminder: Please insert a new DVD to rip."
      log "Idle reminder (24h) sent"
      reminder_stage=4
    fi
  done
}

wait_for_empty_drive() {
  while true; do
    DEVICE="$(find_optical_drive)"
    if [[ -z "$(disc_token)" ]]; then
      return 0
    fi
    set_status "waiting-for-empty"
    log "Drive still contains a disc; waiting for it to eject."
    sleep "$POLL_SECONDS"
  done
}

log "Waiting for the next disc in $DEVICE"
notify "🎬 Movie ripper watcher started. Waiting for disc in $DEVICE"
set_status "idle"
last_disc_token=""

while true; do
  current_token="$(wait_for_disc "$last_disc_token")"
  label="$(disc_display_name)"

  if ! disc_readable; then
    log "Disc detected ($label) but could not read first sector — skipping rip"
    notify "Disc detected on $DEVICE but unreadable: $label"
    last_disc_token="$current_token"
    set_status "eject"
    if eject_disc; then
      log "Disc ejected after unreadable-disc detection"
    else
      log "Unable to eject unreadable disc automatically"
    fi
    wait_for_empty_drive
    continue
  fi

  log "Disc ready for rip: $label on $DEVICE"
  set_status "ripping"
  notify "Starting rip for $label on $DEVICE"

  if [[ -f "$RIP_ONCE_SCRIPT" ]]; then
    RIP_CHILD_PID=""
    bash "$RIP_ONCE_SCRIPT" "$@" &
    RIP_CHILD_PID=$!

    if wait "$RIP_CHILD_PID"; then
      rc=0
    else
      rc=$?
    fi

    RIP_CHILD_PID=""

    if [[ $rc -ne 0 ]]; then
      log "Rip step failed for $label on $DEVICE"
      set_status "error"
      notify "Rip failed for $label on $DEVICE"
      last_disc_token="$current_token"
      set_status "eject"
      if eject_disc; then
        log "Disc ejected after rip failure"
      else
        log "Unable to eject failed rip disc automatically"
      fi
      wait_for_empty_drive
      set_status "idle"
      continue
    fi
  else
    log "No rip-once script found at $RIP_ONCE_SCRIPT; skipping rip and waiting for empty drive"
    set_status "error"
    notify "Watcher missing rip-once script on $DEVICE"
    last_disc_token="$current_token"
    set_status "eject"
    if eject_disc; then
      log "Disc ejected after missing rip-once script"
    else
      log "Unable to eject disc automatically after missing rip-once script"
    fi
    wait_for_empty_drive
    set_status "idle"
    continue
  fi

  log "Rip complete for $label on $DEVICE"
  notify "Completed rip for $label on $DEVICE"
  last_disc_token="$current_token"
  wait_for_empty_drive
  set_status "idle"
done
