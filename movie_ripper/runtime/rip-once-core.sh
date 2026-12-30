#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB_RECORDER="${MOVIE_RIPPER_DB_RECORDER:-$SCRIPT_DIR/lib/db_recorder.py}"
ENV_FILE="${MOVIE_RIPPER_ENV_FILE:-$SCRIPT_DIR/../.env}"

# Preserve per-worker runtime context injected by the control
# service so sourcing the shared .env cannot collapse all workers
# into one identity/device/log path. P0: preserve the FULL set
# (device pins, run/output/log dirs, queue DB, dev-bind flag), and
# restore unset-ness too -- a pin that only exists in .env must not
# leak into a worker that was not given it. In the app container
# (/app/...) compose env_file already injected the environment and
# /app/movie_ripper/.env does not exist, so skip the default file
# there; host/manual runs still source it. An explicitly set
# MOVIE_RIPPER_ENV_FILE is always honoured (with preservation).
PER_WORKER_ENV_VARS=(
  MOVIE_RIPPER_WORKER_ID MOVIE_RIPPER_WORKER_NAME
  MOVIE_RIPPER_LOG_DIR MOVIE_RIPPER_LOG_ROOT
  MOVIE_RIPPER_OUTPUT_ROOT MOVIE_RIPPER_OUTPUT_DIR RIP_OUTPUT_DIR
  MOVIE_RIPPER_RUN_DIR MOVIE_RIPPER_RUN_ID
  MOVIE_RIPPER_LAST_DISC_TOKEN_FILE MOVIE_RIPPER_QUEUE_DB
  MOVIE_RIPPER_MAKEMKV_DEV_BIND MOVIE_RIPPER_DB_RECORDER
  DEVICE RIP_DEVICE AUDIO_CD_SG_DEVICE
  MAKEMKV_DISC_PATH MAKEMKV_SG_DEVICE MAKEMKV_CONTAINER_NAME
  AUDIO_CD_CONTAINER DISC_LABEL DISC_ID
)
declare -A _saved_worker_env=()
declare -A _saved_worker_env_set=()
for _var in "${PER_WORKER_ENV_VARS[@]}"; do
  if [[ -v "$_var" ]]; then
    _saved_worker_env_set["$_var"]=1
    _saved_worker_env["$_var"]="${!_var}"
  fi
done

if [[ -f "$ENV_FILE" ]] && { [[ -n "${MOVIE_RIPPER_ENV_FILE:-}" ]] || [[ "$SCRIPT_DIR" != /app/* ]]; }; then
  set -a
  # shellcheck source=/dev/null
  . "$ENV_FILE"
  set +a
fi

for _var in "${PER_WORKER_ENV_VARS[@]}"; do
  if [[ -n "${_saved_worker_env_set[$_var]:-}" ]]; then
    export "$_var=${_saved_worker_env[$_var]}"
  else
    unset "$_var"
  fi
done
unset _var _saved_worker_env _saved_worker_env_set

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
export DEVICE
MOVIES_BASE="${MOVIE_RIPPER_MOVIES_BASE:-${MOVIES_BASE:-/mnt/jellyfin/Media/Movies}}"
SHOWS_BASE="${MOVIE_RIPPER_SHOWS_BASE:-${SHOWS_BASE:-/mnt/jellyfin/Media/Shows}}"
RIP_OUTPUT_DIR="${MOVIE_RIPPER_OUTPUT_DIR:-${RIP_OUTPUT_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)/output}}"
WORKER_ID="${MOVIE_RIPPER_WORKER_ID:-${MOVIE_RIPPER_WORKER_NAME:-default}}"
WORKER_OUTPUT_ROOT="${MOVIE_RIPPER_OUTPUT_ROOT:-$RIP_OUTPUT_DIR/${WORKER_ID}}"
LOCAL_OUTPUT="$WORKER_OUTPUT_ROOT"
LOG_DIR="${MOVIE_RIPPER_LOG_DIR:-$SCRIPT_DIR/logs}"
RUN_DIR="${MOVIE_RIPPER_RUN_DIR:-$LOG_DIR}"
LOG_FILE="$RUN_DIR/rip.log"
CSV_FILE="$LOG_DIR/rip-log.csv"
STATUS_FILE="$LOG_DIR/status.json"
RUN_EVENTS_FILE="$RUN_DIR/run-events.ndjson"
CONTAINER="${MAKEMKV_CONTAINER_NAME:-makemkv}"
CONTAINER_DISC_PATH="${MAKEMKV_DISC_PATH:-dev:${DEVICE}}"
MAKEMKV_RIP_TIMEOUT_SECONDS="${MAKEMKV_RIP_TIMEOUT_SECONDS:-14400}"
MAKEMKV_TIMEOUT_KILL_AFTER="${MAKEMKV_TIMEOUT_KILL_AFTER:-20}"
MIN_TITLE_LENGTH_SECONDS=70
TMDB_API_KEY="${TMDB_API_KEY:-}"
NOTIFY_SCRIPT="$SCRIPT_DIR/notify-discord.sh"
INSPECT_SCRIPT="$SCRIPT_DIR/inspect-disc.sh"
CLASSIFY_SCRIPT="$SCRIPT_DIR/classify-manifest.py"
COMPLETENESS_SCRIPT="$SCRIPT_DIR/lib/completeness-check.sh"
CAPACITY_CHECK_SCRIPT="$SCRIPT_DIR/lib/preflight-capacity.py"
PREVIEW_SCRIPT="$SCRIPT_DIR/lib/preview-gen.py"
SERIES_SCRIPT="$SCRIPT_DIR/lib/organize-series.sh"
CLASSIFIER_CONFIG="$SCRIPT_DIR/config/classifier.conf"
HISTORY_DIR="$LOG_DIR/rip-history"
PENDING_REVIEW_BASE="$RIP_OUTPUT_DIR/pending_review"
PARTIAL_RECOVERY_BASE="$RIP_OUTPUT_DIR/partial_recovery"
REVIEW_APP_ROOT_URL="${REVIEW_APP_ROOT_URL:-}"
REVIEW_APP_BASE_URL="${REVIEW_APP_BASE_URL:-}"
FILE_MANAGER_BASE_URL="${FILE_MANAGER_BASE_URL:-}"
ALLOW_UDISKS_FALLBACK_MOUNT="${ALLOW_UDISKS_FALLBACK_MOUNT:-0}"
INSPECT_RETRY_MAX="${INSPECT_RETRY_MAX:-3}"
INSPECT_READ_ERROR_RETRY_MAX="${INSPECT_READ_ERROR_RETRY_MAX:-5}"
INSPECT_RETRY_SLEEP_SECONDS="${INSPECT_RETRY_SLEEP_SECONDS:-6}"
INSPECT_READ_ERROR_RETRY_SLEEP_SECONDS="${INSPECT_READ_ERROR_RETRY_SLEEP_SECONDS:-30}"

mkdir -p "$LOG_DIR" "$RUN_DIR" "$LOCAL_OUTPUT" "$HISTORY_DIR" "$PENDING_REVIEW_BASE" "$PARTIAL_RECOVERY_BASE"
touch "$LOG_FILE" "$CSV_FILE"

if [[ ! -f "$STATUS_FILE" ]]; then
  printf '{"title":"","year":"","status":"idle","progress":0,"last_updated":"%s"}\n' "$(date -Iseconds)" > "$STATUS_FILE"
fi

CSV_HEADER='Movie Title,Year,Disc Label,Disc ID,Date Ripped,Rip Duration (s),Main Movie Size (MB),Extras Count,Extras Size (MB),Subtitle Count,Trailer Count,Trailer Size (MB),Classification Lane,Show Name,Season,Disc In Season,Episode Range'
if ! grep -q "^$CSV_HEADER" "$CSV_FILE"; then
  echo "$CSV_HEADER" >> "$CSV_FILE"
fi

log() {
  local tag="[RIPPER:${WORKER_ID}]"
  echo "${tag} $(date '+%Y-%m-%d %H:%M:%S') $1" >> "$LOG_FILE"
}

write_env_value() {
  local key="$1"
  local value="$2"
  local env_file="$SCRIPT_DIR/../.env"

  if [[ -f "$env_file" ]] && grep -q "^${key}=" "$env_file"; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$env_file"
  else
    printf '%s=%s\n' "$key" "$value" >> "$env_file"
  fi
}

prepare_worker_output_dir() {
  local job_key="${1:-${WORKER_ID}-$(date +%Y%m%d_%H%M%S)}"
  local host_root="${2:-$WORKER_OUTPUT_ROOT}"
  local container_root="/output/${WORKER_ID}"
  local job_dir="$job_key"

  mkdir -p "$host_root" "$host_root/$job_dir"
  docker exec "$CONTAINER" sh -c "mkdir -p '$container_root/$job_dir'" >/dev/null 2>&1 || true

  LOCAL_OUTPUT="$host_root/$job_dir"
  CONTAINER_OUTPUT_DIR="$container_root/$job_dir"
  log "📁 Worker output isolated to $LOCAL_OUTPUT (container: $CONTAINER_OUTPUT_DIR)"
}

reset_job_output_dir() {
  local host_job_dir="${1:-$LOCAL_OUTPUT}"
  local container_job_dir="${2:-${CONTAINER_OUTPUT_DIR:-/output/${WORKER_ID}/${JOB_KEY:-default}}}"

  mkdir -p "$host_job_dir"
  rm -rf "$host_job_dir"/* 2>/dev/null || true
  mkdir -p "$host_job_dir"

  if [[ -n "${CONTAINER:-}" ]]; then
    docker exec "$CONTAINER" sh -c "mkdir -p '$container_job_dir' && rm -rf '$container_job_dir'/* && mkdir -p '$container_job_dir'" >/dev/null 2>&1 || true
  fi
}

detect_sg_device_for_current_drive() {
  local device_name sg_name
  device_name=$(basename "$(readlink -f "$DEVICE" 2>/dev/null || echo "$DEVICE")")
  sg_name=$(ls "/sys/block/$device_name/device/scsi_generic/" 2>/dev/null | head -n 1 || true)
  if [[ -z "$sg_name" ]]; then
    return 1
  fi
  printf '/dev/%s\n' "$sg_name"
}

refresh_makemkv_mapping() {
  # Compose binds /dev into makemkv/whipper, so every drive is
  # already visible; recreating the shared makemkv container here
  # would kill a concurrent worker's rip. Nothing to refresh.
  if [[ "${MOVIE_RIPPER_MAKEMKV_DEV_BIND:-}" == "1" ]]; then
    return 0
  fi
  local sg_dev
  if ! sg_dev=$(detect_sg_device_for_current_drive); then
    log "⚠️ Could not detect SG mapping for $DEVICE"
    return 1
  fi

  write_env_value "MAKEMKV_SG_DEVICE" "$sg_dev"
  log "🔄 Refreshing makemkv container mapping with MAKEMKV_SG_DEVICE=$sg_dev"

  if ! docker compose -f "$SCRIPT_DIR/../docker-compose.yml" up -d makemkv >/dev/null 2>&1; then
    log "⚠️ Failed to refresh makemkv container via docker compose"
    return 1
  fi

  return 0
}

cleanup_timedout_makemkv() {
  # Exact device boundary only, and never on an empty/mismatched
  # pin: makemkv is shared, a loose pattern kills another worker.
  [[ -n "${DEVICE:-}" ]] || return 0
  if [[ -n "${MAKEMKV_DISC_PATH:-}" && "$MAKEMKV_DISC_PATH" != "dev:$DEVICE" ]]; then
    return 0
  fi
  local pattern="makemkvcon.*dev:${DEVICE}( |$)"
  docker exec "$CONTAINER" pkill -9 -f "$pattern" >/dev/null 2>&1 || true
}

makemkv_reported_media_error() {
  local log_path="$1"
  [[ -f "$log_path" ]] || return 1
  grep -Eiq 'MEDIUM ERROR|UNRECOVERED READ ERROR|No data available|error .*while reading.*offset|could not read .* from .*|error .* occurred while reading|Hash check failed|Too many hash check errors|Exception: Error while reading input|Failed to save title|[0-9]+ titles? saved, [1-9][0-9]* failed' "$log_path"
}

RIP_FAIL_REASON=""

write_rip_summary() {
  # $1 reason  $2 titles_saved  $3 titles_failed  $4 read_error_lines  $5 tray_open_lines  $6 makemkv_rc
  python3 - "$RUN_DIR/rip-summary.json" "$@" <<'PY' || true
import json, sys
path, reason, saved, failed, rd, tray, rc = sys.argv[1:8]
def n(x):
    return int(x) if str(x).lstrip('-').isdigit() else None
json.dump({"reason": reason, "titles_saved": n(saved), "titles_failed": n(failed),
           "read_error_lines": n(rd), "tray_open_lines": n(tray), "makemkv_rc": n(rc)},
          open(path, "w"), indent=2)
PY
}

run_makemkv() {
  local rc=0 run_log summary saved="" failed="" read_err=0 tray=0
  run_log=$(mktemp)
  RIP_FAIL_REASON=""

  # Capture MakeMKV's own exit code (index 0). Done with set +e because
  # `set -o pipefail` + a trailing `|| true` would lose PIPESTATUS.
  set +e
  docker exec -e HOME=/config "$CONTAINER" timeout -k "$MAKEMKV_TIMEOUT_KILL_AFTER" "$MAKEMKV_RIP_TIMEOUT_SECONDS" \
      /opt/makemkv/bin/makemkvcon -r --noscan --robot --progress=-1 "$@" 2>&1 | tee -a "$LOG_FILE" >"$run_log"
  rc=${PIPESTATUS[0]}
  set -e

  summary=$(grep -E '^MSG:(5037|5036|5005)' "$run_log" | tail -n 1 || true)
  if [[ "$summary" =~ ([0-9]+)[[:space:]]+titles?[[:space:]]+saved ]]; then
    saved="${BASH_REMATCH[1]}"
    if [[ "$summary" =~ ([0-9]+)[[:space:]]+failed ]]; then
      failed="${BASH_REMATCH[1]}"
    else
      failed=0
    fi
  fi
  read_err=$(grep -Ec 'MEDIUM ERROR|UNRECOVERED READ ERROR' "$run_log" || true)
  tray=$(grep -c 'MEDIUM NOT PRESENT' "$run_log" || true)

  # Classify. Order matters: most specific / most actionable first.
  if [[ "$rc" -eq 124 || "$rc" -eq 137 ]]; then
    RIP_FAIL_REASON="timeout"
    log "⚠️ MakeMKV timed out; cleaning targeted orphan process"
    cleanup_timedout_makemkv
  elif [[ "${tray:-0}" -gt 0 && ( "${saved:-0}" -eq 0 || "${failed:-0}" -gt 0 ) ]]; then
    RIP_FAIL_REASON="disc_removed_or_tray_open"
  elif [[ "${read_err:-0}" -gt 0 && ( "$rc" -ne 0 || "${failed:-0}" -gt 0 || "${saved:-0}" -eq 0 ) ]]; then
    RIP_FAIL_REASON="unrecoverable_read_error"
  elif [[ "$rc" -ne 0 ]]; then
    RIP_FAIL_REASON="makemkv_exit_$rc"
  elif [[ "${saved:-0}" -eq 0 ]]; then
    RIP_FAIL_REASON="no_titles_saved"
  elif makemkv_reported_media_error "$run_log"; then
    # Exit 0 and titles saved, but MakeMKV logged read trouble: output may contain glitches.
    RIP_FAIL_REASON="read_errors_but_titles_saved"
  fi

  write_rip_summary "${RIP_FAIL_REASON:-ok}" "$saved" "$failed" "$read_err" "$tray" "$rc"
  log "🧾 MakeMKV finished: rc=$rc saved=${saved:-?} failed=${failed:-?} read_errors=$read_err tray_open=$tray result=${RIP_FAIL_REASON:-ok}"
  record_event "makemkv_end" "rc=$rc saved=${saved:-?} failed=${failed:-?} result=${RIP_FAIL_REASON:-ok}"
  rm -f "$run_log"

  [[ -z "$RIP_FAIL_REASON" ]]
}

# One failure path for both the inspect-first and the legacy rip. Returns 0 only when
# usable MKV output already exists (partial success); otherwise recovers or exits.
handle_rip_exec_failure() {
  local reason="${RIP_FAIL_REASON:-unknown}"
  stop_rip_heartbeat
  if find "$LOCAL_OUTPUT" -type f -name '*.mkv' -size +0c | grep -q .; then
    log "⚠️ MakeMKV problem ($reason) but MKV output exists; continuing with post-rip handling"
    record_event "rip_partial_success" "$reason"
    notify "⚠️ **$CLEAN_LABEL** ripped with problems ($reason). Continuing with the titles that were saved."
    return 0
  fi
  log "❌ MakeMKV rip failed ($reason)"
  record_event "rip_failed" "$reason"
  write_status "error" "$CLEAN_LABEL" 35 "MakeMKV failed: $reason"
  if fallback_copy_disc_files "rip_failed:$reason"; then
    if eject_disc; then
      log "📤 Disc ejected and drive released"
      record_event "disc_ejected"
    else
      log "⚠️ Unable to eject disc automatically"
      record_event "disc_eject_failed"
    fi
    exit 0
  fi
  notify "❌ Rip failed for **$CLEAN_LABEL**: $reason. Automatic recovery could not salvage readable files."
  exit 1
}

should_pull_all_titles() {
  case "${MOVIE_RIPPER_PULL_ALL:-0}" in
    1|true|TRUE|yes|YES|on|ON)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

detect_server_ip() {
  local candidate=""

  if command -v hostname >/dev/null 2>&1; then
    candidate=$(hostname -I 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i !~ /^127\./) { print $i; exit }}')
  fi

  if [[ -z "$candidate" ]] && command -v ip >/dev/null 2>&1; then
    candidate=$(ip route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}')
  fi

  printf '%s' "$candidate"
}

url_encode() {
  python3 - <<'PY' "$1"
import sys
from urllib.parse import quote
print(quote(sys.argv[1], safe=''))
PY
}

SERVER_IP="${MOVIE_RIPPER_SERVER_IP:-$(detect_server_ip)}"
if [[ -z "$REVIEW_APP_ROOT_URL" ]]; then
  if [[ -n "$SERVER_IP" ]]; then
    REVIEW_APP_ROOT_URL="http://$SERVER_IP:5005"
  else
    REVIEW_APP_ROOT_URL="http://houseserver:5005"
  fi
fi
if [[ -z "$REVIEW_APP_BASE_URL" ]]; then
  REVIEW_APP_BASE_URL="$REVIEW_APP_ROOT_URL/review"
fi
if [[ -z "$FILE_MANAGER_BASE_URL" ]]; then
  FILE_MANAGER_BASE_URL="$REVIEW_APP_ROOT_URL/files"
fi

write_status() {
  local status="$1"
  local title="${2:-${CLEAN_LABEL:-}}"
  local progress="${3:-0}"
  local message="${4:-}"
  local phase="${5:-$status}"
  local total_files="${6:-0}"
  local ripped_files="${7:-0}"
  STATUS_STATE="$status"
  STATUS_PROGRESS="$progress"
  STATUS_PHASE="$phase"
  STATUS_MESSAGE="$message"
  python3 - <<'PY' "$STATUS_FILE" "$status" "$title" "$progress" "$message" "$phase" "$total_files" "$ripped_files"
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

status_file = Path(sys.argv[1])
status = sys.argv[2]
title = sys.argv[3]
progress = int(sys.argv[4]) if sys.argv[4].isdigit() else 0
message = sys.argv[5]
phase = sys.argv[6] if len(sys.argv) > 6 else status
total_files = int(sys.argv[7]) if len(sys.argv) > 7 and sys.argv[7].isdigit() else 0
ripped_files = int(sys.argv[8]) if len(sys.argv) > 8 and sys.argv[8].isdigit() else 0

payload = {}
if status_file.exists():
    try:
        payload = json.loads(status_file.read_text())
    except Exception:
        payload = {}

now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
if not payload.get("started_at"):
  payload["started_at"] = now
if status in {"complete", "error", "pending_review", "review"} and not payload.get("ended_at"):
  payload["ended_at"] = now
elif status in {"ripping", "copying", "detected", "inspecting", "classifying", "routing", "waiting", "waiting-for-empty"}:
  payload.pop("ended_at", None)

payload.update(
  {
    "run_id": os.environ.get("MOVIE_RIPPER_RUN_ID", ""),
    "worker_id": os.environ.get("MOVIE_RIPPER_WORKER_ID", os.environ.get("MOVIE_RIPPER_WORKER_NAME", "default")),
    "device": os.environ.get("DEVICE", os.environ.get("RIP_DEVICE", "")),
    "disc_id": os.environ.get("DISC_ID", ""),
    "run_dir": os.environ.get("MOVIE_RIPPER_RUN_DIR", ""),
    "title": title,
    "status": status,
    "phase": phase,
    "progress": progress,
    "message": message,
    "total_files": total_files,
    "ripped_files": ripped_files,
    "last_updated": now,
  }
)
_tmp = status_file.with_name(f"{status_file.name}.tmp.{os.getpid()}")
_tmp.write_text(json.dumps(payload) + "\n")
os.replace(_tmp, status_file)
PY
}

STATUS_STATE="idle"
STATUS_PROGRESS=0
STATUS_PHASE="idle"
STATUS_MESSAGE=""
RIP_HEARTBEAT_PID=""

stop_rip_heartbeat() {
  if [[ -n "$RIP_HEARTBEAT_PID" ]]; then
    kill "$RIP_HEARTBEAT_PID" >/dev/null 2>&1 || true
    wait "$RIP_HEARTBEAT_PID" 2>/dev/null || true
    RIP_HEARTBEAT_PID=""
  fi
}

on_exit() {
  local rc=$?
  stop_rip_heartbeat
  record_event "run_end" "rc=$rc state=${STATUS_STATE:-unknown} reason=${RIP_FAIL_REASON:-none}" || true
  if [[ $rc -ne 0 && "${STATUS_STATE:-}" != "complete" ]]; then
    local msg="rip-once failed (exit $rc)"
    if [[ "${STATUS_STATE:-}" == "error" && -n "${STATUS_MESSAGE:-}" ]]; then
      msg="$STATUS_MESSAGE"
    fi
    write_status "error" "${CLEAN_LABEL:-${DISC_LABEL:-}}" "${STATUS_PROGRESS:-0}" "$msg" "error" "${TOTAL_DISC_FILES:-0}" "${CURRENT_RIPPED_FILES:-0}"
  fi
  exit $rc
}
trap on_exit EXIT

start_rip_heartbeat() {
  stop_rip_heartbeat

  local parent_pid start_epoch progress total_files title_count elapsed_minutes
  parent_pid="$$"
  start_epoch=$(date +%s)

  (
    trap 'exit 0' TERM INT HUP
    while true; do
      if ! kill -0 "$parent_pid" >/dev/null 2>&1; then
        exit 0
      fi

      sleep 30
      elapsed_minutes=$(( ( $(date +%s) - start_epoch ) / 60 ))
      total_files="${TOTAL_DISC_FILES:-0}"
      if [[ ! "$total_files" =~ ^[0-9]+$ ]]; then
        total_files=0
      fi
      title_count=$(find "$LOCAL_OUTPUT" -type f -name '*.mkv' 2>/dev/null | wc -l | tr -d ' ')
      CURRENT_RIPPED_FILES="$title_count"
      progress=$((35 + elapsed_minutes))
      if [[ $total_files -gt 0 ]]; then
        if [[ $title_count -gt $total_files ]]; then
          title_count="$total_files"
        fi
        progress=$((35 + (title_count * 40) / total_files))
      fi
      if [[ $progress -gt 78 ]]; then
        progress=78
      fi
      write_status "ripping" "$CLEAN_LABEL" "$progress" "Copying titles from disc (${title_count}/${total_files} files after ${elapsed_minutes}m)" "copying" "$total_files" "$title_count"
    done
  ) &

  RIP_HEARTBEAT_PID=$!
}

record_event() {
  local event="$1"
  local details="${2:-}"
  python3 - "$RUN_EVENTS_FILE" "$event" "$details" <<'PY'
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

out = Path(sys.argv[1])
payload = {
    "time": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    "event": sys.argv[2],
    "worker_id": os.environ.get("MOVIE_RIPPER_WORKER_ID", os.environ.get("MOVIE_RIPPER_WORKER_NAME", "default")),
    "run_id": os.environ.get("MOVIE_RIPPER_RUN_ID", ""),
    "disc_label": os.environ.get("DISC_LABEL", "unknown"),
    "disc_id": os.environ.get("DISC_ID", "unknown"),
    "device": os.environ.get("DEVICE", os.environ.get("RIP_DEVICE", "")),
    "phase": os.environ.get("STATUS_PHASE", ""),
    "progress": os.environ.get("STATUS_PROGRESS", "0"),
    "details": sys.argv[3],
}
out.parent.mkdir(parents=True, exist_ok=True)
with out.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
PY
  if [[ -f "$DB_RECORDER" ]]; then
    python3 "$DB_RECORDER" event --file "$RUN_EVENTS_FILE" >/dev/null 2>>"$LOG_FILE" || log "SQLite event write failed for $event"
  fi
}

eject_disc() {
  # Do not probe the device after eject: opening it can auto-close the tray.
  if ! command -v eject >/dev/null 2>&1; then
    log "eject command not found; cannot eject $DEVICE"
    return 1
  fi
  local out rc=0
  out="$(timeout --signal=TERM --kill-after=2s 15s eject "$DEVICE" 2>&1)" || rc=$?
  if [[ $rc -ne 0 ]]; then
    log "eject $DEVICE failed (rc=$rc): ${out:-no output}"
    return 1
  fi
  return 0
}

notify() {
  local message="$1"
  local attachment="${2:-}"
  if [[ -f "$NOTIFY_SCRIPT" ]]; then
    export DISCORD_EMBED_MODE="${DISCORD_EMBED_MODE:-1}"
    if [[ -n "$attachment" ]]; then
      bash "$NOTIFY_SCRIPT" "$message" "$attachment" || log "⚠️ Failed to send Discord notification: $message"
    else
      bash "$NOTIFY_SCRIPT" "$message" || log "⚠️ Failed to send Discord notification: $message"
    fi
  else
    log "⚠️ Discord notifier unavailable at $NOTIFY_SCRIPT: $message"
  fi
}

fallback_copy_disc_files() {
  local reason="$1"
  local mountpoint=""
  local mounted_by_script=0
  local stamp
  local target
  local file_count=0

  stamp="$(date +%Y%m%d_%H%M%S)"
  target="$PARTIAL_RECOVERY_BASE/${DISC_ID}_${CLEAN_LABEL}_$stamp"
  mkdir -p "$target"

  mountpoint=$(lsblk -no MOUNTPOINT "$DEVICE" 2>/dev/null | head -n 1 | xargs)
  if [[ -z "$mountpoint" ]] && command -v findmnt >/dev/null 2>&1; then
    mountpoint=$(findmnt -nr -S "$DEVICE" -o TARGET 2>/dev/null | head -n 1 | xargs)
  fi

  if [[ -z "$mountpoint" && "$ALLOW_UDISKS_FALLBACK_MOUNT" == "1" ]] && command -v udisksctl >/dev/null 2>&1; then
    local mount_out
    mount_out=$(udisksctl mount -b "$DEVICE" 2>/dev/null || true)
    mountpoint=$(awk -F' at ' '/Mounted/{print $2}' <<< "$mount_out" | sed 's/\.$//' | head -n 1 | xargs)
    if [[ -n "$mountpoint" ]]; then
      mounted_by_script=1
    fi
  fi

  if [[ -z "$mountpoint" || ! -d "$mountpoint" ]]; then
    log "❌ Fallback copy unavailable: disc is not mounted/readable on host ($reason)"
    record_event "fallback_copy_failed" "mount_unavailable reason=$reason"
    rm -rf "$target"
    return 1
  fi

  log "🛟 Fallback copy: salvaging readable files from $mountpoint to $target ($reason)"
  record_event "fallback_copy_start" "reason=$reason mount=$mountpoint target=$target"

  if command -v rsync >/dev/null 2>&1; then
    rsync -a --ignore-errors --partial "$mountpoint/" "$target/" >> "$LOG_FILE" 2>&1 || true
  else
    cp -a "$mountpoint/." "$target/" >> "$LOG_FILE" 2>&1 || true
  fi

  file_count=$(find "$target" -type f 2>/dev/null | wc -l | tr -d ' ')
  if [[ "${file_count:-0}" -gt 0 ]]; then
    write_status "partial_recovery" "$CLEAN_LABEL" 100 "Recovered $file_count file(s) for manual cleanup"
    notify "🛟 Partial recovery complete for **$CLEAN_LABEL**. Recovered $file_count file(s) to: $target\n\nReason: $reason"
    log "✅ Fallback copy recovered $file_count file(s): $target"
    record_event "fallback_copy_complete" "files=$file_count target=$target"
    if [[ $mounted_by_script -eq 1 ]]; then
      udisksctl unmount -b "$DEVICE" >/dev/null 2>&1 || true
    fi
    return 0
  fi

  log "❌ Fallback copy finished but no files were recovered ($reason)"
  record_event "fallback_copy_failed" "no_files reason=$reason target=$target"
  notify "❌ Partial recovery failed for **$CLEAN_LABEL**. Disc mounted but no readable files could be copied."
  rm -rf "$target"
  if [[ $mounted_by_script -eq 1 ]]; then
    udisksctl unmount -b "$DEVICE" >/dev/null 2>&1 || true
  fi
  return 1
}

manifest_title_count() {
  local manifest_path="$1"
  if [[ -z "$manifest_path" || ! -f "$manifest_path" ]]; then
    echo "0"
    return 0
  fi
  python3 -c 'import json,sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        print(len(json.load(f).get("titles", [])))
except Exception:
    print(0)
' "$manifest_path"
}

# P0 manifest provenance: a manifest is only usable if THIS run's
# inspect produced it. The old code reused any label-matching
# manifest up to 30 min old and, when inspect failed, fell back to
# whatever title-manifest-*.json sorted last in the log dir -- a
# previous disc's (or another attempt's) inventory.
validate_manifest_provenance() {
  # $1 manifest path  $2 inspect start epoch
  local manifest_path="$1" start_epoch="$2"
  [[ -n "$manifest_path" && -f "$manifest_path" ]] || return 1
  case "$(basename "$manifest_path")" in
    title-manifest-*.json) : ;;
    *) log "Rejecting manifest with unexpected name: $manifest_path"; return 1 ;;
  esac
  python3 - "$manifest_path" "$start_epoch" "$DEVICE" "$DISC_LABEL" <<'PY'
import json, os, sys
path, start_epoch, device, label = sys.argv[1:5]
try:
    manifest = json.load(open(path, encoding="utf-8"))
except Exception as exc:
    print(f"unreadable manifest: {exc}", file=sys.stderr)
    sys.exit(1)
# 2s slack for clock/filesystem timestamp granularity.
if os.path.getmtime(path) < int(start_epoch) - 2:
    print("manifest predates this inspect run", file=sys.stderr)
    sys.exit(1)
if manifest.get("disc_device") != device:
    print(f"manifest device {manifest.get('disc_device')!r} != {device!r}",
          file=sys.stderr)
    sys.exit(1)
mlabel = str(manifest.get("disc_label") or "")
# Unlabelled discs get Unknown_<stamp> on both sides, stamps differ.
if mlabel != label and not (mlabel.startswith("Unknown_")
                            and label.startswith("Unknown_")):
    print(f"manifest label {mlabel!r} != {label!r}", file=sys.stderr)
    sys.exit(1)
PY
}

run_inspect() {
  # Runs inspect-disc, captures the manifest path it prints, and
  # validates provenance. Sets LATEST_MANIFEST only on success;
  # returns inspect's rc (nonzero = caller must abort, no fallback).
  local start_epoch tmp rc=0 manifest_path="" attempt
  start_epoch="$(date +%s)"
  LATEST_MANIFEST=""
  # One retry on inspect timeout (124/137/143): a transient read
  # hang (Dec 30 RoboCop, HARDWARE ERROR timeout at 3.5GB) should
  # not abort the disc outright. Other failures abort at once.
  for attempt in 1 2; do
    rc=0
    tmp="$(mktemp "$RUN_DIR/.inspect-out.XXXXXX")"
    "$INSPECT_SCRIPT" >"$tmp" 2>&1 || rc=$?
    cat "$tmp" >> "$RUN_DIR/inspect.log"
    manifest_path="$(grep '^Manifest saved: ' "$tmp" | tail -n 1 | sed 's/^Manifest saved: //' || true)"
    rm -f "$tmp"
    if [[ $rc -eq 0 ]]; then
      break
    fi
    if [[ $attempt -eq 1 && ( $rc -eq 124 || $rc -eq 137 || $rc -eq 143 ) ]]; then
      log "Inspect timed out (exit $rc); retrying once in 10s"
      sleep 10
      start_epoch="$(date +%s)"
      continue
    fi
    return "$rc"
  done
  if [[ -z "$manifest_path" ]]; then
    log "Inspect succeeded but printed no manifest path; refusing to guess one"
    return 1
  fi
  if ! validate_manifest_provenance "$manifest_path" "$start_epoch"; then
    log "Inspect manifest failed provenance check: $manifest_path"
    return 1
  fi
  LATEST_MANIFEST="$manifest_path"
  return 0
}

abort_inspect_failure() {
  local rc="$1"
  log "Inspect step failed (exit $rc); aborting with no manifest fallback. See $RUN_DIR/inspect.log"
  record_event "inspect_failed" "rc=$rc"
  notify "Not starting the rip for **$CLEAN_LABEL**: disc inspection failed (exit $rc), so there is no trustworthy title inventory. Check the inspection log before retrying."
  write_status "error" "$CLEAN_LABEL" 20 "Stopped: disc inspection failed" "error" "0" "0"
  write_rip_summary "inspect_failed" 0 0 0 0 "$rc"
  exit 1
}

inspect_failure_reason() {
  local manifest_path="$1"
  if [[ -z "$manifest_path" || ! -f "$manifest_path" ]]; then
    echo "unknown"
    return 0
  fi

  local inventory_file
  inventory_file=$(python3 -c 'import json,sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        print(json.load(f).get("inventory_file", ""))
except Exception:
    print("")
' "$manifest_path")

  if [[ -z "$inventory_file" || ! -f "$inventory_file" ]]; then
    echo "unknown"
    return 0
  fi

  if grep -qi "can't find any usable optical drives" "$inventory_file"; then
    echo "drive_unavailable"
    return 0
  fi

  if grep -qi "MEDIUM ERROR:UNRECOVERED READ ERROR\|Failed to open disc\|was skipped due to navigation error" "$inventory_file"; then
    echo "read_error"
    return 0
  fi

  echo "unknown"
  return 0
}

json_field() {
  local payload="$1"
  local key="$2"
  local default_value="${3:-}"
  python3 -c 'import json,sys
key = sys.argv[1]
default = sys.argv[2] if len(sys.argv) > 2 else ""
try:
    raw = sys.stdin.read().strip()
    if not raw:
        raise ValueError("empty payload")
    data = json.loads(raw)
    value = data.get(key, default)
    if isinstance(value, (dict, list)):
        print(json.dumps(value))
    else:
        print(value)
except Exception:
    print(default)
' "$key" "$default_value" <<< "$payload"
}

unique_dest() {
  local path="$1"
  if [[ ! -e "$path" ]]; then
    printf '%s' "$path"
    return 0
  fi

  local dir base stem suffix candidate i
  dir=$(dirname "$path")
  base=$(basename "$path")
  stem="${base%.*}"
  suffix=""
  if [[ "$base" == *.* ]]; then
    suffix=".${base##*.}"
  fi

  i=2
  while true; do
    candidate="$dir/${stem}_$i$suffix"
    if [[ ! -e "$candidate" ]]; then
      printf '%s' "$candidate"
      return 0
    fi
    i=$((i + 1))
  done
}

unique_dir() {
  local path="$1"
  if [[ ! -e "$path" ]]; then
    printf '%s' "$path"
    return 0
  fi

  local candidate i
  i=2
  while true; do
    candidate="${path}_$i"
    if [[ ! -e "$candidate" ]]; then
      printf '%s' "$candidate"
      return 0
    fi
    i=$((i + 1))
  done
}

json_list_csv_field() {
  local payload="$1"
  local key="$2"
  python3 -c 'import json,sys
key = sys.argv[1]
try:
    raw = sys.stdin.read().strip()
    if not raw:
        raise ValueError("empty payload")
    data = json.loads(raw)
    value = data.get(key, [])
    if isinstance(value, list):
        print(",".join(str(v) for v in value))
    elif value is None:
        print("")
    else:
        print(str(value))
except Exception:
    print("")
' "$key" <<< "$payload"
}

csv_count() {
  local csv_value="$1"
  if [[ -z "$csv_value" ]]; then
    echo "0"
    return 0
  fi
  awk -F',' '{print NF}' <<< "$csv_value"
}

clean_movie_name() {
  local raw="$1"
  local proper_case
  proper_case=$(echo "$raw" | sed -E 's/_/ /g' | awk '{for(i=1;i<=NF;i++) $i=toupper(substr($i,1,1)) tolower(substr($i,2))}1')
  echo "$proper_case" | sed -E 's/[\\/:*?\"<>|]/-/g; s/  */ /g; s/^ *| *$//g'
}

tmdb_lookup() {
  local query="$1"
  python3 - "$query" "$TMDB_API_KEY" <<'PY'
import json, sys, urllib.request, urllib.parse
query = sys.argv[1]
api_key = sys.argv[2]
result = {"title": "", "year": "", "overview": "", "vote_average": 0.0}
try:
    url = (
        "https://api.themoviedb.org/3/search/movie"
        f"?api_key={urllib.parse.quote(api_key)}"
        f"&query={urllib.parse.quote(query)}&page=1&language=en-US"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "movie-ripper/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read())
    results = data.get("results", [])
    if results:
        first = results[0]
        result["title"] = first.get("title", "")
        result["year"] = (first.get("release_date") or "")[:4]
        result["overview"] = (first.get("overview") or "")[:300]
        result["vote_average"] = first.get("vote_average", 0.0)
except Exception:
    pass
print(json.dumps(result))
PY
}

get_disc_id() {
  blkid -o value -s UUID "$DEVICE" 2>/dev/null || echo "unknown-disc-$(date +%s)"
}

DISC_LABEL=$(blkid -o value -s LABEL "$DEVICE" 2>/dev/null | grep -v '^data$' | head -n 1 || true)
[[ -z "$DISC_LABEL" ]] && DISC_LABEL="Unknown_$(date +%Y%m%d_%H%M%S)"
DISC_ID=$(get_disc_id)
export DISC_LABEL DISC_ID
CLEAN_LABEL=$(clean_movie_name "$DISC_LABEL")
MOVIE_TITLE="$CLEAN_LABEL"
MOVIE_YEAR="unknown"
WORKER_OUTPUT_ROOT="${MOVIE_RIPPER_OUTPUT_ROOT:-$RIP_OUTPUT_DIR/${WORKER_ID}}"
mkdir -p "$WORKER_OUTPUT_ROOT"
JOB_KEY="${DISC_ID:-${WORKER_ID}}_$(date +%Y%m%d_%H%M%S)"
prepare_worker_output_dir "$JOB_KEY" "$WORKER_OUTPUT_ROOT"
log "💿 Detected label: $CLEAN_LABEL"
write_status "detected" "$CLEAN_LABEL" 5 "Disc detected" "detected" "0" "0"

TMDB_JSON=$(tmdb_lookup "$CLEAN_LABEL" 2>/dev/null || echo '{}')
TMDB_TITLE=$(echo "$TMDB_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("title",""))' 2>/dev/null || echo "")
[[ -n "$TMDB_TITLE" ]] && MOVIE_TITLE="$TMDB_TITLE"
TMDB_YEAR=$(echo "$TMDB_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("year",""))' 2>/dev/null || echo "")
[[ "$TMDB_YEAR" =~ ^[0-9]{4}$ ]] && MOVIE_YEAR="$TMDB_YEAR"
MOVIE_OVERVIEW=$(echo "$TMDB_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("overview","")[:280])' 2>/dev/null || echo "")
MOVIE_VOTE=$(echo "$TMDB_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("vote_average",0))' 2>/dev/null || echo "0")
log "🎬 TMDB result: $MOVIE_TITLE ($MOVIE_YEAR) ⭐ $MOVIE_VOTE"

LATEST_MANIFEST=""
log "🔍 Running inspection-first metadata capture..."
write_status "inspecting" "$CLEAN_LABEL" 10 "Inspecting disc titles" "inspecting" "0" "0"
record_event "inspect_start"
inspect_rc=0
run_inspect || inspect_rc=$?
if [[ $inspect_rc -ne 0 ]]; then
  abort_inspect_failure "$inspect_rc"
fi
record_event "inspect_end"

DISC_CLASSIFICATION="movie"
RIP_TARGET="all"
COMPLETENESS_STATUS="new_disc"
MISSING_TITLES=""
MISSING_TITLE_COUNT=0
if [[ -z "$LATEST_MANIFEST" ]]; then
  log "BLOCKED: No inspection manifest; refusing an all-title rip because output capacity cannot be estimated."
  record_event "capacity_preflight_unavailable" "manifest_missing"
  notify "Not starting the rip for **$CLEAN_LABEL**: the disc title inventory is unavailable, so output size cannot be checked. Check the inspection log before retrying."
  write_status "error" "$CLEAN_LABEL" 20 "Stopped: title size estimate unavailable" "error" "0" "0"
  exit 1
else
  log "📄 Using inspection manifest: $LATEST_MANIFEST"
  write_status "inspecting" "$CLEAN_LABEL" 15 "Using inspection manifest"
  record_event "manifest_found" "$LATEST_MANIFEST"

  MANIFEST_TITLES=$(manifest_title_count "$LATEST_MANIFEST")
  if [[ "$MANIFEST_TITLES" == "0" ]]; then
    log "⚠️ Initial inspection manifest has zero titles; retrying inspection"
    DRIVE_RESET_ATTEMPTED=0
    retry=1
    max_retries="$INSPECT_RETRY_MAX"
    while [[ $retry -le $max_retries ]]; do
      INSPECT_FAILURE_REASON=$(inspect_failure_reason "$LATEST_MANIFEST")
      retry_sleep="$INSPECT_RETRY_SLEEP_SECONDS"
      if [[ "$INSPECT_FAILURE_REASON" == "drive_unavailable" && $DRIVE_RESET_ATTEMPTED -eq 0 ]]; then
        log "⚠️ MakeMKV reports no usable optical drives. Refreshing SG mapping and restarting container '$CONTAINER' once."
        DEVICE="$(find_optical_drive)"
        RIP_DEVICE="$DEVICE"
        CONTAINER_DISC_PATH="${MAKEMKV_DISC_PATH:-dev:${DEVICE}}"
        record_event "inspect_drive_error" "mapping_refresh device=$DEVICE"
        refresh_makemkv_mapping || true
        if [[ "${MOVIE_RIPPER_MAKEMKV_DEV_BIND:-}" != "1" ]]; then
          docker restart "$CONTAINER" >/dev/null 2>&1 || true
          sleep 8
        fi
        DRIVE_RESET_ATTEMPTED=1
      elif [[ "$INSPECT_FAILURE_REASON" == "read_error" ]]; then
        max_retries="$INSPECT_READ_ERROR_RETRY_MAX"
        retry_sleep="$INSPECT_READ_ERROR_RETRY_SLEEP_SECONDS"
        log "⚠️ MakeMKV inspect hit disc open/read/navigation errors; retrying inspect with ${retry_sleep}s backoff."
        record_event "inspect_read_error" "retry_without_restart"
      fi

      sleep "$retry_sleep"
      log "🔁 Re-running inspect attempt $retry/$max_retries"
      record_event "inspect_retry" "attempt=$retry"
      inspect_rc=0
      run_inspect || inspect_rc=$?
      if [[ $inspect_rc -ne 0 ]]; then
        abort_inspect_failure "$inspect_rc"
      fi
      MANIFEST_TITLES=$(manifest_title_count "$LATEST_MANIFEST")
      if [[ "$MANIFEST_TITLES" != "0" ]]; then
        log "✅ Inspection retry recovered with $MANIFEST_TITLES title(s)"
        record_event "inspect_retry_recovered" "titles=$MANIFEST_TITLES"
        break
      fi
      retry=$((retry + 1))
    done
  fi

  if [[ "${MANIFEST_TITLES:-0}" == "0" ]]; then
    INSPECT_FAILURE_REASON=$(inspect_failure_reason "$LATEST_MANIFEST")
    log "❌ Manifest exists but contains zero titles after retries. Aborting before rip."
    record_event "manifest_empty" "$LATEST_MANIFEST"
    if fallback_copy_disc_files "inspect_empty:$INSPECT_FAILURE_REASON"; then
      if eject_disc; then
        log "📤 Disc ejected and drive released"
        record_event "disc_ejected"
      else
        log "⚠️ Unable to eject disc automatically"
        record_event "disc_eject_failed"
      fi
      exit 0
    fi
    if [[ "$INSPECT_FAILURE_REASON" == "drive_unavailable" ]]; then
      notify "❌ MakeMKV could not access any optical drive for **$CLEAN_LABEL** after retries. Aborting before rip; check container device mapping and drive availability."
    elif [[ "$INSPECT_FAILURE_REASON" == "read_error" ]]; then
      notify "❌ MakeMKV could not read **$CLEAN_LABEL** after retries (unrecoverable media/navigation errors). Aborting before rip; this disc likely has bad sectors or authoring defects."
    else
      notify "❌ Inspection manifest is empty for **$CLEAN_LABEL** after retries. Aborting before rip; check inspect-disc parser/logs."
    fi
    exit 1
  fi

  if [[ -f "$CLASSIFY_SCRIPT" ]]; then
    notify "💿 Disc detected: **$CLEAN_LABEL**. Starting inspection-first rip."
    START_TIME=$(date +%s)
    write_status "classifying" "$CLEAN_LABEL" 20 "Classifying disc" "classifying" "${TOTAL_DISC_FILES:-0}" "0"

    CLASSIFICATION_JSON=$(python3 "$CLASSIFY_SCRIPT" "$LATEST_MANIFEST" --write-manifest --config "$CLASSIFIER_CONFIG" || true)
    if [[ -n "$CLASSIFICATION_JSON" ]]; then
      TITLE_COUNT=$(json_field "$CLASSIFICATION_JSON" title_count 0)
      if [[ "$TITLE_COUNT" == "0" ]]; then
        log "❌ Classifier reported zero titles. Aborting before rip."
        record_event "manifest_empty" "$LATEST_MANIFEST"
        notify "❌ Classifier reported zero titles for **$CLEAN_LABEL**. Aborting before rip; check inspect-disc/classifier logs."
        exit 1
      fi
      DISC_CLASSIFICATION=$(json_field "$CLASSIFICATION_JSON" disc_classification movie)
      log "🧠 Disc classification result: $DISC_CLASSIFICATION"
      log "$CLASSIFICATION_JSON"
      record_event "classify_done" "$DISC_CLASSIFICATION"

      if [[ -x "$COMPLETENESS_SCRIPT" ]]; then
        COMPLETENESS_JSON=$("$COMPLETENESS_SCRIPT" "$LATEST_MANIFEST" "$MOVIES_BASE" "$HISTORY_DIR" || true)
        if [[ -n "$COMPLETENESS_JSON" ]]; then
          DISC_ID=$(json_field "$COMPLETENESS_JSON" disc_id "$DISC_ID")
          COMPLETENESS_STATUS=$(json_field "$COMPLETENESS_JSON" status new_disc)
          MISSING_TITLES=$(json_list_csv_field "$COMPLETENESS_JSON" missing_titles)
          MISSING_TITLE_COUNT=$(csv_count "$MISSING_TITLES")
          log "🧾 Completeness status: $COMPLETENESS_STATUS (disc_id=$DISC_ID)"
          record_event "completeness_done" "$COMPLETENESS_STATUS"

          if [[ "$COMPLETENESS_STATUS" == "fully_ripped" ]]; then
            notify "ℹ️ Disc already fully ripped for **$CLEAN_LABEL**. No missing titles found; ejecting disc."
            record_event "skip_fully_ripped"
            if eject_disc; then
              log "📤 Disc ejected and drive released"
              record_event "disc_ejected"
            else
              log "⚠️ Unable to eject disc automatically"
              record_event "disc_eject_failed"
            fi
            exit 0
          fi

          if [[ "$COMPLETENESS_STATUS" == "partial_missing" && -n "$MISSING_TITLES" ]]; then
            RIP_TARGET="$MISSING_TITLES"
            log "🔁 Re-rip target narrowed to missing title indices: $RIP_TARGET"
            notify "ℹ️ Disc already exists in history for **$CLEAN_LABEL**. Copying $MISSING_TITLE_COUNT missing title(s)."
          elif [[ "$COMPLETENESS_STATUS" == "partial_missing" ]]; then
            notify "ℹ️ Disc already exists in history for **$CLEAN_LABEL** but no explicit missing titles were found; skipping rip and ejecting."
            record_event "skip_partial_without_missing"
            if eject_disc; then
              log "📤 Disc ejected and drive released"
              record_event "disc_ejected"
            else
              log "⚠️ Unable to eject disc automatically"
              record_event "disc_eject_failed"
            fi
            exit 0
          fi
        fi
      fi
    fi
  fi
  if ! python3 "$CAPACITY_CHECK_SCRIPT" "$LATEST_MANIFEST" "$RIP_TARGET" "$LOCAL_OUTPUT" "$MIN_TITLE_LENGTH_SECONDS" 2>&1 | tee -a "$LOG_FILE"; then
    log "BLOCKED: Capacity preflight rejected this rip; MakeMKV was not started."
    record_event "capacity_preflight_failed" "target=$RIP_TARGET"
    notify "Not starting the rip for **$CLEAN_LABEL** because the estimated output for the selected titles exceeds safe free space."
    write_status "error" "$CLEAN_LABEL" 25 "Stopped by capacity preflight" "error" "${TOTAL_DISC_FILES:-0}" "0"
    exit 1
  fi

  TOTAL_DISC_FILES=$(manifest_title_count "$LATEST_MANIFEST")
  reset_job_output_dir "$LOCAL_OUTPUT" "$CONTAINER_OUTPUT_DIR"
  record_event "rip_start" "mode=inspect_first lane=$DISC_CLASSIFICATION target=$RIP_TARGET output=$CONTAINER_OUTPUT_DIR"
  write_status "ripping" "$CLEAN_LABEL" 35 "Copying titles from disc (0/${TOTAL_DISC_FILES} files)" "copying" "$TOTAL_DISC_FILES" "0"
  start_rip_heartbeat
  if should_pull_all_titles; then
    log "🧱 Pull-all mode enabled: copying every title regardless of runtime or heuristic filtering."
  fi
  RIP_EXEC_FAILED=0
  if [[ "$RIP_TARGET" == "all" ]]; then
    if should_pull_all_titles; then
      if ! run_makemkv mkv "$CONTAINER_DISC_PATH" all "$CONTAINER_OUTPUT_DIR"; then
        RIP_EXEC_FAILED=1
      fi
    else
      if ! run_makemkv --minlength="$MIN_TITLE_LENGTH_SECONDS" mkv "$CONTAINER_DISC_PATH" all "$CONTAINER_OUTPUT_DIR"; then
        RIP_EXEC_FAILED=1
      fi
    fi
  else
    IFS=',' read -ra _RIP_INDICES <<< "$RIP_TARGET"
    for _idx in "${_RIP_INDICES[@]}"; do
      _idx="${_idx// /}"
      if should_pull_all_titles; then
        if ! run_makemkv mkv "$CONTAINER_DISC_PATH" "$_idx" "$CONTAINER_OUTPUT_DIR"; then
          RIP_EXEC_FAILED=1
          break
        fi
      else
        if ! run_makemkv --minlength="$MIN_TITLE_LENGTH_SECONDS" mkv "$CONTAINER_DISC_PATH" "$_idx" "$CONTAINER_OUTPUT_DIR"; then
          RIP_EXEC_FAILED=1
          break
        fi
      fi
    done
  fi

  if [[ $RIP_EXEC_FAILED -ne 0 ]]; then
    handle_rip_exec_failure
  fi
fi

stop_rip_heartbeat

START_TIME=$(date +%s)

found_mkv=0
attempts=0
while [[ $attempts -lt 30 ]]; do
  if find "$LOCAL_OUTPUT" -type f -name '*.mkv' | grep -q .; then
    found_mkv=1
    break
  fi
  sleep 10
  attempts=$((attempts + 1))
  log "⏳ Waiting for MKV output... attempt $attempts"
done

if [[ $found_mkv -eq 0 ]]; then
  log "❌ No MKV files found after waiting"
  write_status "error" "$CLEAN_LABEL" 35 "No MKV files found"
  record_event "rip_failed" "no_output_files"
  if fallback_copy_disc_files "rip_no_output_files"; then
    if eject_disc; then
      log "📤 Disc ejected and drive released"
      record_event "disc_ejected"
    else
      log "⚠️ Unable to eject disc automatically"
      record_event "disc_eject_failed"
    fi
    exit 0
  fi
  notify "❌ Rip failed for **$CLEAN_LABEL**: No MKV files found after waiting, and recovery copy could not salvage readable files."
  exit 1
fi

readarray -t MKV_FILES < <(find "$LOCAL_OUTPUT" -type f -name '*.mkv' | sort)
write_status "routing" "$CLEAN_LABEL" 80 "Routing ripped files"
if [[ "$MOVIE_YEAR" =~ ^[0-9]{4}$ ]]; then
  OUTPUT_NAME="$MOVIE_TITLE ($MOVIE_YEAR)"
else
  OUTPUT_NAME=$(clean_movie_name "$MOVIE_TITLE")
fi

if [[ "$DISC_CLASSIFICATION" == "series" ]]; then
  OUTPUT_NAME="$CLEAN_LABEL"
fi

MAIN_MOVIE_SIZE_MB=0
EXTRAS_COUNT=0
EXTRAS_SIZE=0
EXTRAS_SIZE_MB=0
TRAILER_COUNT=0
TRAILER_SIZE=0
TRAILER_SIZE_MB=0
REVIEW_COUNT=0
SUBTITLE_COUNT=0

SERIES_HANDLED=0
SHOW_NAME=""
SEASON=""
DISC_IN_SEASON=""
EPISODE_RANGE=""
if [[ "$DISC_CLASSIFICATION" == "series" && -n "$LATEST_MANIFEST" && -f "$SERIES_SCRIPT" ]]; then
  SERIES_OUTPUT=$(bash "$SERIES_SCRIPT" "$LATEST_MANIFEST" "$LOCAL_OUTPUT" "$SHOWS_BASE" "$HISTORY_DIR" "$DISC_ID" "$DISC_LABEL" || true)
  if [[ -n "$SERIES_OUTPUT" ]]; then
    SERIES_STATUS=$(json_field "$SERIES_OUTPUT" status "")
    if [[ "$SERIES_STATUS" == "ok" ]]; then
      SERIES_HANDLED=1
      SHOW_NAME=$(json_field "$SERIES_OUTPUT" show_name "")
      SEASON=$(json_field "$SERIES_OUTPUT" season "")
      DISC_IN_SEASON=$(json_field "$SERIES_OUTPUT" disc_in_season "")
      EPISODE_RANGE=$(json_field "$SERIES_OUTPUT" episode_range "")
      SUBTITLE_COUNT=$(json_field "$SERIES_OUTPUT" subtitle_count 0)
      MAIN_MOVIE_SIZE_MB=0
      REVIEW_COUNT=0
      record_event "series_organized" "$SHOW_NAME S${SEASON} disc=${DISC_IN_SEASON} $EPISODE_RANGE"
      log "📺 Series lane organized: $SHOW_NAME season $SEASON disc ${DISC_IN_SEASON:-?} ($EPISODE_RANGE)"
    else
      log "⚠️ Series organizer did not complete; falling back to generic routing"
      log "$SERIES_OUTPUT"
    fi
  fi
fi

if [[ $SERIES_HANDLED -eq 0 ]]; then

if [[ "$DISC_CLASSIFICATION" == "series" ]]; then
  FINAL_OUTPUT="$SHOWS_BASE/$OUTPUT_NAME/Season 01/Disc 01"
else
  FINAL_OUTPUT="$MOVIES_BASE/$OUTPUT_NAME"
fi
FINAL_OUTPUT=$(unique_dir "$FINAL_OUTPUT")
mkdir -p "$FINAL_OUTPUT"
if [[ "$DISC_CLASSIFICATION" != "series" ]]; then
  EXTRAS_OUTPUT="$FINAL_OUTPUT/Extras"
  TRAILERS_OUTPUT="$FINAL_OUTPUT/Trailers"
  mkdir -p "$EXTRAS_OUTPUT" "$TRAILERS_OUTPUT"
fi

declare -A SUGGESTED_BY_FILE
declare -A INDEX_BY_FILE
declare -A SUGGESTED_BY_INDEX
if [[ -n "$LATEST_MANIFEST" ]]; then
  while IFS=$'\t' read -r out idx suggested; do
    [[ -z "$out" ]] && continue
    SUGGESTED_BY_FILE["$out"]="$suggested"
    INDEX_BY_FILE["$out"]="$idx"
    if [[ -n "$idx" && "$idx" != "None" ]]; then
      SUGGESTED_BY_INDEX["$idx"]="$suggested"
    fi
  done < <(python3 - <<'PY' "$LATEST_MANIFEST"
import json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
for row in manifest.get('titles', []):
    print(f"{row.get('output_filename','')}\t{row.get('index','')}\t{row.get('suggested','extra')}")
PY
  )
fi

MAIN_MOVIE_SIZE_MB=0
EXTRAS_COUNT=0
EXTRAS_SIZE=0
TRAILER_COUNT=0
TRAILER_SIZE=0
EXTRA_INDEX=0
TRAILER_INDEX=0
REVIEW_COUNT=0
PENDING_DIR=$(unique_dir "$PENDING_REVIEW_BASE/${DISC_ID}_$CLEAN_LABEL")
ROUTE_FILE="$LOG_DIR/last-route-map.tsv"
: > "$ROUTE_FILE"

for FILE in "${MKV_FILES[@]}"; do
  BASENAME=$(basename "$FILE")
  SIZE=$(stat -c%s "$FILE")
  SUGGESTED="${SUGGESTED_BY_FILE[$BASENAME]:-extra}"
  TITLE_INDEX="${INDEX_BY_FILE[$BASENAME]:-unknown}"

  if [[ "$TITLE_INDEX" == "unknown" && "$BASENAME" =~ _t([0-9]+)\.mkv$ ]]; then
    TITLE_INDEX="${BASH_REMATCH[1]}"
    TITLE_INDEX=$((10#$TITLE_INDEX))
    SUGGESTED="${SUGGESTED_BY_INDEX[$TITLE_INDEX]:-$SUGGESTED}"
  fi

  if [[ "$DISC_CLASSIFICATION" == "series" ]]; then
    TITLE_STEM="${BASENAME%.*}"
    DEST=$(unique_dest "$FINAL_OUTPUT/${TITLE_STEM}_t${TITLE_INDEX}.mkv")
  else
    case "$SUGGESTED" in
      main_feature)
        DEST=$(unique_dest "$FINAL_OUTPUT/$OUTPUT_NAME.mkv")
        MAIN_MOVIE_SIZE_MB=$((SIZE / 1024 / 1024))
        ;;
      trailer)
        TRAILER_INDEX=$((TRAILER_INDEX + 1))
        DEST=$(unique_dest "$TRAILERS_OUTPUT/trailer_$TRAILER_INDEX.mkv")
        TRAILER_COUNT=$((TRAILER_COUNT + 1))
        TRAILER_SIZE=$((TRAILER_SIZE + SIZE))
        ;;
      review)
        EXTRA_INDEX=$((EXTRA_INDEX + 1))
        DEST=$(unique_dest "$EXTRAS_OUTPUT/review_$EXTRA_INDEX.mkv")
        EXTRAS_COUNT=$((EXTRAS_COUNT + 1))
        EXTRAS_SIZE=$((EXTRAS_SIZE + SIZE))
        ;;
      episode_candidate|extra)
        EXTRA_INDEX=$((EXTRA_INDEX + 1))
        DEST=$(unique_dest "$EXTRAS_OUTPUT/extra_$EXTRA_INDEX.mkv")
        EXTRAS_COUNT=$((EXTRAS_COUNT + 1))
        EXTRAS_SIZE=$((EXTRAS_SIZE + SIZE))
        ;;
      *)
        EXTRA_INDEX=$((EXTRA_INDEX + 1))
        DEST=$(unique_dest "$EXTRAS_OUTPUT/extra_$EXTRA_INDEX.mkv")
        EXTRAS_COUNT=$((EXTRAS_COUNT + 1))
        EXTRAS_SIZE=$((EXTRAS_SIZE + SIZE))
        ;;
    esac
  fi

  if mv "$FILE" "$DEST"; then
    log "✅ Moved $BASENAME to: $DEST ($SUGGESTED)"
    printf '%s\t%s\t%s\t%s\n' "$TITLE_INDEX" "$BASENAME" "$SUGGESTED" "$DEST" >> "$ROUTE_FILE"
  else
    log "❌ Failed to move $BASENAME"
  fi
done

EXTRAS_SIZE_MB=$((EXTRAS_SIZE / 1024 / 1024))
TRAILER_SIZE_MB=$((TRAILER_SIZE / 1024 / 1024))
SUBTITLE_COUNT=0
for SUB in "$LOCAL_OUTPUT"/*.srt "$LOCAL_OUTPUT"/*.sub "$LOCAL_OUTPUT"/*.idx; do
  [[ -e "$SUB" ]] || continue
  SUB_BASENAME=$(basename "$SUB")
  if [[ "$DISC_CLASSIFICATION" == "series" ]]; then
    TARGET_SUB=$(unique_dest "$FINAL_OUTPUT/$SUB_BASENAME")
    if mv "$SUB" "$TARGET_SUB"; then
      log "✅ Moved subtitle: $SUB_BASENAME"
      SUBTITLE_COUNT=$((SUBTITLE_COUNT + 1))
    fi
  elif [[ $REVIEW_COUNT -gt 0 ]]; then
    mkdir -p "$PENDING_DIR"
    TARGET_SUB=$(unique_dest "$PENDING_DIR/$SUB_BASENAME")
    if mv "$SUB" "$TARGET_SUB"; then
      log "🟡 Staged subtitle for review: $SUB_BASENAME"
      SUBTITLE_COUNT=$((SUBTITLE_COUNT + 1))
    fi
  else
    TARGET_SUB=$(unique_dest "$FINAL_OUTPUT/$SUB_BASENAME")
    if mv "$SUB" "$TARGET_SUB"; then
      log "✅ Moved subtitle: $SUB_BASENAME"
      SUBTITLE_COUNT=$((SUBTITLE_COUNT + 1))
    fi
  fi
done

if [[ $REVIEW_COUNT -gt 0 && -n "$LATEST_MANIFEST" ]]; then
  cp "$LATEST_MANIFEST" "$PENDING_DIR/manifest.json"
  python3 - <<'PY' "$PENDING_DIR/manifest.json" "$DISC_ID"
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
disc_id = sys.argv[2]
data = json.loads(path.read_text())
data['disc_id'] = disc_id
path.write_text(json.dumps(data, indent=2) + '\n')
PY
  if [[ -f "$PREVIEW_SCRIPT" ]]; then
    python3 "$PREVIEW_SCRIPT" "$PENDING_DIR/manifest.json" "$PENDING_DIR" --suggestions review >/dev/null 2>&1 || true
  fi
  write_status "pending_review" "$OUTPUT_NAME" 100 "Waiting for manual review"
  record_event "review_staged" "$PENDING_DIR count=$REVIEW_COUNT"
fi
fi

END_TIME=$(date +%s)
RIP_DURATION=$((END_TIME - START_TIME))
DATE_RIPPED="$(date '+%Y-%m-%d %H:%M:%S')"

if [[ -n "$LATEST_MANIFEST" ]]; then
  log "📝 Inspection manifest captured for analysis: $LATEST_MANIFEST"
fi

echo "\"$MOVIE_TITLE\",\"$MOVIE_YEAR\",\"$DISC_LABEL\",\"$DISC_ID\",\"$DATE_RIPPED\",$RIP_DURATION,$MAIN_MOVIE_SIZE_MB,$EXTRAS_COUNT,$EXTRAS_SIZE_MB,$SUBTITLE_COUNT,$TRAILER_COUNT,$TRAILER_SIZE_MB,\"$DISC_CLASSIFICATION\",\"$SHOW_NAME\",\"$SEASON\",\"$DISC_IN_SEASON\",\"$EPISODE_RANGE\"" >> "$CSV_FILE"

if [[ $SERIES_HANDLED -eq 0 && -n "$LATEST_MANIFEST" && -f "$ROUTE_FILE" ]]; then
  python3 - <<'PY' "$LATEST_MANIFEST" "$ROUTE_FILE" "$HISTORY_DIR" "$DISC_ID" "$DATE_RIPPED"
import json
import re
import sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
route_path = Path(sys.argv[2])
history_dir = Path(sys.argv[3])
disc_id = sys.argv[4]
ripped_at = sys.argv[5]

manifest = json.loads(manifest_path.read_text())
route = {}
route_by_index = {}
for line in route_path.read_text().splitlines():
  if not line.strip():
    continue
  idx, output_name, suggested, final_path = line.split('\t', 3)
  parsed_idx = int(idx) if str(idx).isdigit() else None
  entry = {
    'index': parsed_idx if parsed_idx is not None else idx,
    'suggested': suggested,
    'final_path': final_path,
  }
  route[output_name] = entry
  if parsed_idx is not None:
    route_by_index[parsed_idx] = entry

index_re = re.compile(r"_t(\d+)\.mkv$", re.IGNORECASE)

for row in manifest.get('titles', []):
  out = row.get('output_filename')
  routed = route.get(out)
  if not routed:
    title_idx = row.get('index')
    if isinstance(title_idx, int):
      routed = route_by_index.get(title_idx)
  if not routed and isinstance(out, str):
    m = index_re.search(out)
    if m:
      routed = route_by_index.get(int(m.group(1)))
  if routed:
    row['final_path'] = routed['final_path']
    row['suggested'] = routed['suggested']

manifest['disc_id'] = disc_id
manifest['ripped_at'] = ripped_at
history_dir.mkdir(parents=True, exist_ok=True)
history_path = history_dir / f'{disc_id}.json'
history_path.write_text(json.dumps(manifest, indent=2) + '\n')
print(str(history_path))
PY
fi

# No external JSON tool here (missing in the app image; set -e
# the finish line). write_status is the python status path; a
# pending-review rip keeps its pending_review status.
if [[ $REVIEW_COUNT -eq 0 ]]; then
  write_status "complete" "$OUTPUT_NAME" 100 "Rip complete"
fi
if [[ $SERIES_HANDLED -eq 1 ]]; then
  notify "📺 Series rip complete for **$SHOW_NAME** season $SEASON ($EPISODE_RANGE)"
elif [[ $REVIEW_COUNT -gt 0 ]]; then
  REVIEW_MANIFEST="$PENDING_DIR/manifest.json"
  CONTACT_SHEET=""
  if [[ -f "$REVIEW_MANIFEST" ]]; then
    CONTACT_SHEET=$(python3 - <<'PY' "$REVIEW_MANIFEST"
import json
import sys
from pathlib import Path
m = json.loads(Path(sys.argv[1]).read_text())
for row in m.get('titles', []):
    if str(row.get('suggested', '')).lower() == 'review' and row.get('contact_sheet'):
        print(Path(sys.argv[1]).parent / row.get('contact_sheet'))
        break
PY
    )
  fi

  REVIEW_MSG="🟡 Rip complete for **$OUTPUT_NAME** with $REVIEW_COUNT title(s) pending review. Review: $REVIEW_APP_BASE_URL/$DISC_ID | Files: $FILE_MANAGER_BASE_URL"
  if [[ -n "$CONTACT_SHEET" && -f "$CONTACT_SHEET" ]]; then
    notify "$REVIEW_MSG" "$CONTACT_SHEET"
  else
    notify "$REVIEW_MSG"
  fi
else
  RICH_SUMMARY=$(python3 - \
    "${LATEST_MANIFEST:-}" \
    "${ROUTE_FILE:-}" \
    "$OUTPUT_NAME" \
    "$MOVIE_OVERVIEW" \
    "$MOVIE_VOTE" \
    "$RIP_DURATION" \
    "$COMPLETENESS_STATUS" \
    "$MISSING_TITLE_COUNT" \
    <<'PY'
import json, sys
from pathlib import Path

manifest_path   = sys.argv[1]
route_path      = sys.argv[2]
output_name     = sys.argv[3]
overview        = sys.argv[4]
vote            = sys.argv[5]
duration_s      = int(sys.argv[6]) if sys.argv[6].isdigit() else 0
comp_status     = sys.argv[7]
missing_count   = sys.argv[8]

durations = {}
try:
    manifest = json.loads(Path(manifest_path).read_text())
    for t in manifest.get("titles", []):
        durations[int(t["index"])] = t.get("duration", "?")
except Exception:
    pass

main_dur, main_size_mb = "?", 0
extras, trailers = [], []
count = 0
try:
    for line in Path(route_path).read_text().splitlines():
        parts = line.split("\t", 3)
        if len(parts) < 4:
            continue
        idx_s, filename, suggested, final_path = parts
        idx = int(idx_s) if idx_s.isdigit() else -1
        dur = durations.get(idx, "?")
        try:
            size_mb = Path(final_path.strip()).stat().st_size // 1024 // 1024
        except Exception:
            size_mb = 0
        count += 1
        if suggested == "main_feature":
            main_dur = dur
            main_size_mb = size_mb
        elif suggested == "extra":
            extras.append((Path(filename).name, dur, size_mb))
        elif suggested == "trailer":
            trailers.append((Path(filename).name, dur, size_mb))
except Exception:
    pass

mins = duration_s // 60
secs = duration_s % 60

lines = []
if comp_status == "partial_missing":
  if count > 0:
    lines.append(f"✅ **{output_name}** — copied {count}/{missing_count} missing title(s)")
  else:
    lines.append(f"✅ **{output_name}** — copied 0/{missing_count} missing title(s)")
else:
    lines.append(f"✅ **{output_name}** rip complete")

try:
    v = float(vote)
    if v > 0:
        lines.append(f"⭐ {v:.1f}/10  |  🕐 Rip time: {mins}m {secs}s")
except ValueError:
    lines.append(f"🕐 Rip time: {mins}m {secs}s")

if overview:
    lines.append(f"📖 _{overview}_")

lines.append(f"🎬 Main feature: {main_dur}  ({main_size_mb} MB)")

if extras:
    lines.append(f"\n📦 Extras ({len(extras)}):")
    for name, dur, sz in extras:
        lines.append(f"  • {name} — {dur}  ({sz} MB)")

if trailers:
    lines.append(f"\n🎥 Trailers ({len(trailers)}):")
    for name, dur, sz in trailers:
        lines.append(f"  • {name} — {dur}  ({sz} MB)")

print("\n".join(lines))
PY
  )
  MOVIE_FILES_URL="$FILE_MANAGER_BASE_URL/$(url_encode "$OUTPUT_NAME")"
  notify "$RICH_SUMMARY

📂 Files: $MOVIE_FILES_URL"
fi
record_event "rip_complete" "classification=$DISC_CLASSIFICATION"
log "🎉 Inspection-first rip complete for \"$OUTPUT_NAME\""

if eject_disc; then
  log "📤 Disc ejected and drive released"
  record_event "disc_ejected"
else
  log "⚠️ Unable to eject disc automatically"
  record_event "disc_eject_failed"
fi
