#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$SCRIPT_DIR"
ENV_FILE="${MOVIE_RIPPER_ENV_FILE:-$ROOT_DIR/.env}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck source=/dev/null
  . "$ENV_FILE"
  set +a
fi

WORKER_ID="${1:-${MOVIE_RIPPER_WORKER_ID:-ripper-a}}"
RIP_DEVICE="${2:-${RIP_DEVICE:-/dev/sr0}}"
LOG_DIR="${3:-${MOVIE_RIPPER_LOG_DIR:-$ROOT_DIR/next/logs/$WORKER_ID}}"
QUEUE_DB="${MOVIE_RIPPER_QUEUE_DB:-$ROOT_DIR/system/database/media-ripper-queue.db}"
OUTPUT_ROOT="${MOVIE_RIPPER_OUTPUT_ROOT:-$ROOT_DIR/output/$WORKER_ID}"

ensure_output_ownership() {
  local path="$1"
  local desired_uid desired_gid current_owner

  desired_uid="$(id -u 2>/dev/null || echo 0)"
  desired_gid="$(id -g 2>/dev/null || echo 0)"

  mkdir -p "$path"
  current_owner="$(stat -c '%u:%g' "$path" 2>/dev/null || true)"
  if [[ -n "$current_owner" && "$current_owner" != "${desired_uid}:${desired_gid}" ]]; then
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx 'makemkv'; then
      docker exec makemkv chown -R "${desired_uid}:${desired_gid}" /output >/dev/null 2>&1 || true
    fi
    if command -v sudo >/dev/null 2>&1; then
      sudo chown -R "${desired_uid}:${desired_gid}" "$ROOT_DIR/output" >/dev/null 2>&1 || true
    fi
    current_owner="$(stat -c '%u:%g' "$path" 2>/dev/null || true)"
    if [[ -n "$current_owner" && "$current_owner" != "${desired_uid}:${desired_gid}" ]]; then
      printf 'Warning: %s is still not owned by %s:%s; stale root-owned output directories must be fixed before the ripper can create job folders.\n' "$path" "$desired_uid" "$desired_gid" >&2
    fi
  fi
}

ensure_output_ownership "$OUTPUT_ROOT"
mkdir -p "$LOG_DIR" "$(dirname "$QUEUE_DB")"

export MOVIE_RIPPER_WORKER_ID="$WORKER_ID"
export MOVIE_RIPPER_WORKER_NAME="$WORKER_ID"
export MOVIE_RIPPER_LOG_DIR="$LOG_DIR"
export MOVIE_RIPPER_OUTPUT_ROOT="$OUTPUT_ROOT"
export MOVIE_RIPPER_QUEUE_DB="$QUEUE_DB"
export RIP_DEVICE="$RIP_DEVICE"
export MOVIE_RIPPER_LOG_PREFIX="[$WORKER_ID]"

python3 "$SCRIPT_DIR/queue_manager.py" --db-path "$QUEUE_DB" init-db >/dev/null 2>&1 || true
python3 "$SCRIPT_DIR/queue_manager.py" --db-path "$QUEUE_DB" register-worker --worker-id "$WORKER_ID" --device "$RIP_DEVICE" --log-dir "$LOG_DIR" --resource-budget '{"max_concurrent_jobs":1,"max_network_mbps":0,"max_write_iops":0}' >/dev/null

printf 'Starting watcher %s on %s with logs in %s\n' "$WORKER_ID" "$RIP_DEVICE" "$LOG_DIR" >&2
exec bash "$SCRIPT_DIR/runtime/rip-cycle.sh"
