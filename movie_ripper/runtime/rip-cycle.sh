#!/bin/bash
set -euo pipefail
export DISCORD_EMBED_MODE="${DISCORD_EMBED_MODE:-1}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB_RECORDER="${MOVIE_RIPPER_DB_RECORDER:-$SCRIPT_DIR/lib/db_recorder.py}"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RIP_ONCE_SCRIPT="${MOVIE_RIPPER_RIP_ONCE_SCRIPT:-$SCRIPT_DIR/rip-once-core.sh}"
AUDIO_RIP_SCRIPT="$SCRIPT_DIR/rip-audio-cd.sh"
AUDIO_RIP_CONTAINER="whipper-audio"
NOTIFY_SCRIPT="${MOVIE_RIPPER_NOTIFY_SCRIPT:-$SCRIPT_DIR/notify-discord.sh}"
WORKER_ID="${MOVIE_RIPPER_WORKER_ID:-${MOVIE_RIPPER_WORKER_NAME:-default}}"
LOG_ROOT="${MOVIE_RIPPER_LOG_ROOT:-$ROOT_DIR/next/logs}"
LOG_DIR="${MOVIE_RIPPER_LOG_DIR:-$LOG_ROOT/${WORKER_ID:-default}}"
LAST_DISC_TOKEN_FILE="${MOVIE_RIPPER_LAST_DISC_TOKEN_FILE:-$LOG_DIR/last-disc-token}"
LOG_FILE="$LOG_DIR/rip-cycle.log"
STATUS_FILE="$LOG_DIR/worker-state.txt"
STATUS_JSON_FILE="$LOG_DIR/status.json"
RIP_CHILD_PID=""

mkdir -p "$LOG_DIR"
touch "$LOG_FILE" "$STATUS_FILE" "$STATUS_JSON_FILE"

kill_container_makemkv() {
  # Killing the host-side `docker exec` does NOT stop makemkvcon inside the container.
  local pattern="makemkvcon.*${MAKEMKV_DISC_PATH:-dev:${DEVICE:-}}"
  docker exec "${MAKEMKV_CONTAINER_NAME:-makemkv}" pkill -9 -f "$pattern" >/dev/null 2>&1 || true
}

handle_shutdown() {
  local reason="${1:-stopped}"
  local pid="${RIP_CHILD_PID:-}"

  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    # The child was started with setsid, so -PID is its whole process group
    # (rip-once, docker exec, tee).
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    sleep 1
    kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
  fi
  kill_container_makemkv

  # A rip was in flight: close out its run record so the history shows "stopped".
  if [[ -n "$pid" && -n "${RUN_DIR:-}" ]] && declare -F finish_run >/dev/null; then
    finish_run "stopped" 143
  fi

  log "Worker shutdown requested (${reason})"
  set_status "$reason"
  exit 0
}

trap 'handle_shutdown "stopped"' INT TERM

set_status() {
  local state="$1"
  local detail="${2:-}"
  local now
  now="$(date -Iseconds)"
  STATUS_DISC_LABEL="${label:-}" STATUS_MEDIA_TYPE="${MEDIA_TYPE:-}" \
  python3 - "$STATUS_FILE" "$STATUS_JSON_FILE" "$state" "$now" "$detail" <<'PY'
import json, os, sys
from pathlib import Path
status_path = Path(sys.argv[1])
json_path = Path(sys.argv[2])
state = sys.argv[3]
now = sys.argv[4]
detail = sys.argv[5] if len(sys.argv) > 5 else ""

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

if payload.get('phase') != state or not payload.get('phase_since'):
    payload['phase_since'] = now
if detail:
    payload['detail'] = detail
elif payload.get('phase') != state:
    payload['detail'] = ''
if os.environ.get('STATUS_DISC_LABEL'):
    payload['disc_label'] = os.environ['STATUS_DISC_LABEL']
elif state == 'waiting' and detail.startswith('Waiting for disc'):
    payload.pop('disc_label', None)
if os.environ.get('STATUS_MEDIA_TYPE'):
    payload['media_type'] = os.environ['STATUS_MEDIA_TYPE']
elif state == 'waiting' and detail.startswith('Waiting for disc'):
    payload.pop('media_type', None)

payload.update({
    'status': state,
    'phase': state,
    'state': state,
    'worker_id': os.environ.get('MOVIE_RIPPER_WORKER_ID', os.environ.get('MOVIE_RIPPER_WORKER_NAME', 'default')),
    'device': os.environ.get('DEVICE', os.environ.get('RIP_DEVICE', '')),
    'run_id': os.environ.get('MOVIE_RIPPER_RUN_ID', ''),
    'run_dir': os.environ.get('MOVIE_RIPPER_RUN_DIR', ''),
    'last_updated': now,
})

status_path.write_text(state + '\n', encoding='utf-8')
json_path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
PY
  if [[ -f "$DB_RECORDER" ]]; then
    python3 "$DB_RECORDER" status --state "$state" --worker "$WORKER_ID" --device "${DEVICE:-${RIP_DEVICE:-}}" --log-dir "$LOG_DIR" --time "$now" >/dev/null 2>>"$LOG_FILE" || log "SQLite worker status write failed for $state"
  fi
}

log() {
  local tag="[RIP-CYCLE:${WORKER_ID}]"
  echo "${tag} $(date '+%Y-%m-%d %H:%M:%S') $1" | tee -a "$LOG_FILE" >&2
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

remember_disc_token() {
  local token="${1:-}"
  [[ -n "$token" ]] || return 0
  local tmp_file="${LAST_DISC_TOKEN_FILE}.tmp.$$"
  printf '%s\n' "$token" > "$tmp_file"
  mv -f "$tmp_file" "$LAST_DISC_TOKEN_FILE"
  last_disc_token="$token"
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
    if timeout --signal=TERM --kill-after=2s 10s dvd+rw-mediainfo "$d" >/dev/null 2>&1; then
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
export DEVICE
# Clear kernel per-drive auto-close; post-eject media probes otherwise retract the tray.
disable_drive_autoclose() {
  python3 -c 'import fcntl,os,struct,sys; fd=os.open(sys.argv[1], os.O_RDONLY|os.O_NONBLOCK); fcntl.ioctl(fd, 0x5321, struct.pack("i", 1)); os.close(fd)' "$DEVICE" >/dev/null 2>&1     || log "Could not disable auto-close for $DEVICE"
}
disable_drive_autoclose
POLL_SECONDS="${RIP_POLL_SECONDS:-5}"
IDLE_REMINDER_1="${RIP_IDLE_REMINDER_1:-3600}"
IDLE_REMINDER_2="${RIP_IDLE_REMINDER_2:-10800}"
IDLE_REMINDER_3="${RIP_IDLE_REMINDER_3:-28800}"
IDLE_REMINDER_4="${RIP_IDLE_REMINDER_4:-86400}"

log "Watcher starting for worker=$WORKER_ID device=$DEVICE"
set_status "starting"

audio_cd_toc() {
  timeout --signal=TERM --kill-after=2s 15s \
    docker exec "$AUDIO_RIP_CONTAINER" timeout --signal=TERM --kill-after=2s 10s \
    cdparanoia -d "${AUDIO_CD_SG_DEVICE:-/dev/sg2}" -Q 2>&1
}

audio_cd_has_tracks() {
  [[ "$1" == *"Table of contents (audio tracks only):"* ]] &&
    printf '%s\n' "$1" | grep -Eq '^[[:space:]]*[0-9]+[.][[:space:]]'
}

audio_cd_present() {
  local toc
  toc="$(audio_cd_toc 2>/dev/null || true)"
  audio_cd_has_tracks "$toc"
}

video_disc_present() {
  timeout --signal=TERM --kill-after=2s 10s dvd+rw-mediainfo "$DEVICE" 2>/dev/null | grep -qi "Mounted Media"
}

disc_present() {
  audio_cd_present || video_disc_present
}

disc_readable() {
  timeout --signal=TERM --kill-after=2s 10s dd if="$DEVICE" bs=2048 count=1 of=/dev/null 2>/dev/null
}

disc_label() {
  blkid -o value -s LABEL "$DEVICE" 2>/dev/null | grep -v '^data$' | head -n 1 || true
}

disc_uuid() {
  blkid -o value -s UUID "$DEVICE" 2>/dev/null | head -n 1 || true
}

disc_token() {
  local audio_toc
  audio_toc="$(audio_cd_toc 2>/dev/null || true)"
  if audio_cd_has_tracks "$audio_toc"; then
    printf '%s\n' "$audio_toc" | sha256sum | cut -c1-16
    return 0
  fi
  if ! video_disc_present; then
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
  timeout --signal=TERM --kill-after=2s 10s dvd+rw-mediainfo "$DEVICE" 2>/dev/null | md5sum | cut -c1-16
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
    # Re-read the guard file each poll so the dashboard's
    # "Retry disc" (clear-guard) unblocks a running watcher.
    local file_token=""
    if [[ -s "$LAST_DISC_TOKEN_FILE" ]]; then
      IFS= read -r file_token < "$LAST_DISC_TOKEN_FILE" || true
    fi
    if [[ "$file_token" != "$last_token" ]]; then
      last_token="$file_token"
    fi
    token="$(disc_token)"
    if [[ -n "$token" && "$token" != "$last_token" ]]; then
      echo "$token"
      return 0
    fi

    if [[ -n "$token" ]]; then
      set_status "waiting" "Disc present in $DEVICE but already handled (guard) - eject it, or use Retry disc on the Ripper page to rip it again"
      if (( idle_seconds % 300 == 0 )); then
        log "Disc present in $DEVICE but matches completed-disc guard; waiting for a different disc or guard clear"
      fi
    else
      label="" MEDIA_TYPE=""
      set_status "waiting" "Waiting for disc in $DEVICE"
      if (( idle_seconds % 300 == 0 )); then
        log "Waiting for disc in $DEVICE (last_token=${last_token:-none}, idle ${idle_seconds}s)"
      fi
    fi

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
  local waited=0 initial_token="${1:-$(disc_token)}" current_token
  while true; do
    DEVICE="$(find_optical_drive)"
    current_token="$(disc_token)"
    if [[ -z "$current_token" ]]; then
      return 0
    fi
    if [[ -n "$initial_token" && "$current_token" != "$initial_token" ]]; then
      log "A different disc is present; continuing with the new disc."
      return 0
    fi
    # Whipper/MakeMKV eject is best-effort and failed silently
    # Dec 28, 2026 (completed CD sat in the ASUS). Retry eject
    # from here every minute instead of waiting forever.
    if (( waited % 60 == 0 )); then
      log "Drive still contains a disc; attempting eject of $DEVICE"
      if eject_disc; then
        set_status "waiting-for-empty" "Eject sent to $DEVICE; waiting for tray"
      else
        set_status "waiting-for-empty" "Disc still in $DEVICE and eject is failing - pop the tray manually"
        log "Eject of $DEVICE failed; will retry"
      fi
    else
      set_status "waiting-for-empty" "Waiting for disc to eject from $DEVICE"
    fi
    waited=$((waited + POLL_SECONDS))
    sleep "$POLL_SECONDS"
  done
}

# ---- per-run bookkeeping -------------------------------------------------
# Every disc attempt gets its own directory: $LOG_DIR/runs/<timestamp>_<label>/
#   rip.log / run-events.ndjson / inspect.log / rip-once.stdout.log / result.json
# plus one summary line per attempt appended to $LOG_DIR/runs.ndjson.
slugify() { printf '%s' "$1" | tr -c 'A-Za-z0-9._-' '_' | cut -c1-40; }

adopt_legacy_logs() {
  # One-time: a pre-existing flat rip.log would be clobbered by the symlink below.
  if [[ -f "$LOG_DIR/rip.log" && ! -L "$LOG_DIR/rip.log" ]]; then
    mkdir -p "$LOG_DIR/runs/_pre-per-run"
    mv "$LOG_DIR/rip.log" "$LOG_DIR/runs/_pre-per-run/rip.log"
    [[ -f "$LOG_DIR/run-events.ndjson" ]] && mv "$LOG_DIR/run-events.ndjson" "$LOG_DIR/runs/_pre-per-run/" || true
  fi
}

start_run() {
  RUN_ID="$(date +%Y%m%d_%H%M%S)"
  RUN_DIR="$LOG_DIR/runs/${RUN_ID}_$(slugify "$label")"
  RUN_STARTED_EPOCH="$(date +%s)"
  mkdir -p "$RUN_DIR"
  adopt_legacy_logs
  ln -sfn "$RUN_DIR" "$LOG_DIR/current-run"
  ln -sfn "$RUN_DIR/rip.log" "$LOG_DIR/rip.log"   # keeps worker-status.sh working
  export MOVIE_RIPPER_RUN_ID="$RUN_ID" MOVIE_RIPPER_RUN_DIR="$RUN_DIR"
}

finish_run() {
  local outcome="$1" rc="$2"
  python3 - "$RUN_DIR" "$LOG_DIR/runs.ndjson" "$WORKER_ID" "$label" "$DEVICE" "$RUN_ID" \
            "$RUN_STARTED_EPOCH" "$(date +%s)" "$outcome" "$rc" <<'PY' || true
import json, sys
run_dir, index, worker, label, device, run_id, start, end, outcome, rc = sys.argv[1:11]
rec = {"run_id": run_id, "worker": worker, "disc_label": label, "device": device,
       "started_epoch": int(start), "ended_epoch": int(end),
       "duration_s": int(end) - int(start), "outcome": outcome,
       "exit_code": int(rc), "run_dir": run_dir}
try:  # failure reason / title counts written by rip-once-core
    rec.update(json.load(open(f"{run_dir}/rip-summary.json")))
except Exception:
    pass
open(f"{run_dir}/result.json", "w").write(json.dumps(rec, indent=2) + "\n")
open(index, "a").write(json.dumps(rec) + "\n")
PY
  if [[ -f "$DB_RECORDER" ]]; then
    python3 "$DB_RECORDER" finish --result "$RUN_DIR/result.json" --csv "$LOG_DIR/rip-log.csv" --index "$LOG_DIR/runs.ndjson" >/dev/null 2>>"$LOG_DIR/rip-cycle.log" || log "SQLite run write failed for $RUN_ID"
  fi
}

log "Waiting for the next disc in $DEVICE"
notify "🎬 Movie ripper watcher started. Waiting for disc in $DEVICE"
set_status "idle" "Watcher started; waiting for disc in $DEVICE"
last_disc_token=""
if [[ -s "$LAST_DISC_TOKEN_FILE" ]]; then
  IFS= read -r last_disc_token < "$LAST_DISC_TOKEN_FILE" || true
  if [[ -n "$last_disc_token" ]]; then
    log "Loaded completed-disc guard; waiting for a different disc."
  fi
fi

while true; do
  current_token="$(wait_for_disc "$last_disc_token")"
  if audio_cd_present; then
    MEDIA_TYPE="audio_cd"
    label="Audio CD"
  else
    MEDIA_TYPE="video_disc"
    label="$(disc_display_name)"
  fi

  if [[ "$MEDIA_TYPE" != "audio_cd" ]] && ! disc_readable; then
    log "Disc detected ($label) but could not read first sector — skipping rip"
    notify "Disc detected on $DEVICE but unreadable: $label"
    set_status "eject"
    if eject_disc; then
      log "Disc ejected after unreadable-disc detection"
    else
      log "Unable to eject unreadable disc automatically"
    fi
    # no guard token: only completed rips are remembered
    wait_for_empty_drive "$current_token"
    set_status "idle"
    continue
  fi

  start_run
  if [[ "$MEDIA_TYPE" == "audio_cd" ]] && ! mountpoint -q /mnt/jellyfin; then
    log "Skipping CD rip because /mnt/jellyfin is not mounted (run $RUN_ID)"
    set_status "error"
    notify "CD rip skipped for $label on $DEVICE
The Music drive is not mounted at /mnt/jellyfin, so no files were written. Mount it and reinsert the CD."
    python3 - "$RUN_DIR/rip-summary.json" <<'PY'
import json
import sys
with open(sys.argv[1], "w", encoding="utf-8") as stream:
    json.dump({"reason": "music_storage_not_mounted", "rip_tool": "whipper"}, stream, indent=2)
    stream.write("\n")
PY
    finish_run "failed_storage_unmounted" 1
    set_status "eject"
    if eject_disc; then
      log "CD ejected because Music storage was not mounted"
    else
      log "Unable to eject CD after Music storage preflight failure"
    fi
    # no guard token: only completed rips are remembered
    wait_for_empty_drive "$current_token"
    set_status "idle"
    continue
  fi
  log "Disc ready for rip: $label on $DEVICE (run $RUN_ID, logs: $RUN_DIR)"
  set_status "ripping" "Ripping $label on $DEVICE (run $RUN_ID)"
  notify "Starting rip for $label on $DEVICE"

  rip_script="$RIP_ONCE_SCRIPT"
  if [[ "$MEDIA_TYPE" == "audio_cd" ]]; then
    rip_script="$AUDIO_RIP_SCRIPT"
  fi
  if [[ ! -f "$rip_script" ]]; then
    log "No rip script found at $rip_script; skipping rip and waiting for empty drive"
    set_status "error"
    notify "Watcher missing rip-once script on $DEVICE"
    finish_run "error_missing_script" 127
    set_status "eject"
    eject_disc && log "Disc ejected after missing rip-once script" \
               || log "Unable to eject disc automatically after missing rip-once script"
    # no guard token: only completed rips are remembered
    wait_for_empty_drive "$current_token"
    set_status "idle"
    continue
  fi

  if [[ "$MEDIA_TYPE" == "audio_cd" ]]; then
    setsid bash "$rip_script" "$DEVICE" "$RUN_DIR" >>"$RUN_DIR/rip-once.stdout.log" 2>&1 &
  else
    kill_container_makemkv        # clear any orphan from a previous aborted run
    setsid bash "$rip_script" "$@" >>"$RUN_DIR/rip-once.stdout.log" 2>&1 &
  fi
  RIP_CHILD_PID=$!
  if wait "$RIP_CHILD_PID"; then rc=0; else rc=$?; fi
  RIP_CHILD_PID=""
  if [[ "$MEDIA_TYPE" != "audio_cd" ]]; then
    kill_container_makemkv
  fi

  if [[ $rc -ne 0 ]]; then
    log "Rip step failed for $label on $DEVICE (exit $rc) — see $RUN_DIR"
    set_status "error"
    failure_detail="The rip failed before it could save files. Check the run log for the tool error."
    if grep -qi "Input/output error" "$RUN_DIR/rip-once.stdout.log"; then
      if [[ "$MEDIA_TYPE" == "audio_cd" ]]; then
        failure_detail="Whipper could not create the CD output folder because Music storage returned an input/output error. Check that JellyfinDrive is mounted at /mnt/jellyfin."
      else
        failure_detail="The ripper hit an input/output error while reading or writing media. Check the source drive and destination storage."
      fi
    elif grep -qi "No space left on device" "$RUN_DIR/rip-once.stdout.log"; then
      failure_detail="Destination storage is full. Free space before retrying."
    elif [[ "$MEDIA_TYPE" == "audio_cd" ]] && grep -qiE 'rip\.log: Permission denied|Permission denied.*rip\.log' "$RUN_DIR/rip-once.stdout.log"; then
      failure_detail="The ripper could not write to this run's rip.log. Check permissions on the run-log directory."
    elif grep -qi "Permission denied" "$RUN_DIR/rip-once.stdout.log"; then
      failure_detail="The ripper cannot write to its destination folder. Check folder ownership and permissions."
    elif [[ "$MEDIA_TYPE" == "audio_cd" ]] && grep -q '"reason": "audio_postprocess_failed"' "$RUN_DIR/rip-summary.json" 2>/dev/null; then
      failure_detail="The CD rip finished, but tagging or Opus conversion failed. Check the run log and any preserved FLAC files."
    elif [[ "$MEDIA_TYPE" == "audio_cd" ]]; then
      failure_detail="Whipper could not complete the CD rip. Check the run log for its detailed error."
    elif grep -q '"reason": "makemkv_exit_1"' "$RUN_DIR/rip-summary.json" 2>/dev/null; then
      failure_detail="MakeMKV could not finish reading or copying the disc. Check its log for read or copy-protection errors."
    else
      failure_detail="MakeMKV could not complete the rip. Check the run log for its detailed error."
    fi
    notify "Rip failed for $label on $DEVICE (exit $rc)
$failure_detail
Run log: $RUN_DIR/rip-once.stdout.log"
    finish_run "failed" "$rc"
    set_status "eject"
    if eject_disc; then
      log "Disc ejected after rip failure"
    else
      log "Unable to eject failed rip disc automatically"
    fi
    # no guard token: only completed rips are remembered
    wait_for_empty_drive "$current_token"
    set_status "idle"
    continue
  fi

  set_status "complete" "Rip complete for $label on $DEVICE"
  log "Rip complete for $label on $DEVICE"
  notify "Completed rip for $label on $DEVICE"
  finish_run "complete" 0
  remember_disc_token "$current_token"
  set_status "eject" "Rip complete; ejecting $label from $DEVICE"
  if eject_disc; then
    log "Disc ejected after completed rip"
  else
    log "Eject after completed rip failed; wait loop will retry"
  fi
  wait_for_empty_drive "$current_token"
  set_status "idle"
done
