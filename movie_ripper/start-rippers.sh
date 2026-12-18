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

QUEUE_DB="${MOVIE_RIPPER_QUEUE_DB:-$ROOT_DIR/system/database/media-ripper-queue.db}"

ensure_runtime_ownership() {
  local desired_uid desired_gid
  desired_uid="$(id -u 2>/dev/null || echo 0)"
  desired_gid="$(id -g 2>/dev/null || echo 0)"

  mkdir -p "$ROOT_DIR/output" "$ROOT_DIR/next/logs" "$(dirname "$QUEUE_DB")"

  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx 'makemkv'; then
    docker exec makemkv chown -R "${desired_uid}:${desired_gid}" /output >/dev/null 2>&1 || true
  fi

  if command -v sudo >/dev/null 2>&1; then
    sudo chown -R "${desired_uid}:${desired_gid}" "$ROOT_DIR/output" "$ROOT_DIR/next/logs" >/dev/null 2>&1 || true
  else
    chown -R "${desired_uid}:${desired_gid}" "$ROOT_DIR/output" "$ROOT_DIR/next/logs" >/dev/null 2>&1 || true
  fi
}

ensure_runtime_ownership
python3 "$SCRIPT_DIR/queue_manager.py" --db-path "$QUEUE_DB" init-db >/dev/null 2>&1 || true

if [[ $# -eq 0 ]]; then
  declare -A seen_devices=()
  mapfile -t detected_devices < <(
    for d in /dev/sr* /dev/cdrom /dev/dvd /dev/hdc /dev/hdd /dev/scd*; do
      [[ -e "$d" ]] || continue
      canonical_device="$(readlink -f "$d" 2>/dev/null || printf '%s' "$d")"
      if [[ -n "${seen_devices[$canonical_device]:-}" ]]; then
        continue
      fi
      seen_devices["$canonical_device"]=1

      if dvd+rw-mediainfo "$d" >/dev/null 2>&1; then
        printf '%s\n' "$canonical_device"
        continue
      fi

      case "$(basename "$d")" in
        sr*|scd*|hdc|hdd|dvd|cdrom)
          printf '%s\n' "$canonical_device"
          ;;
      esac
    done | sort -u
  )

  if [[ ${#detected_devices[@]} -eq 0 ]]; then
    echo "No optical drives were detected automatically. Use explicit worker/device pairs, for example:" >&2
    echo "  bash ./v2/start-rippers.sh ripper-a /dev/sr0 ripper-b /dev/sr1" >&2
    exit 1
  fi

  args=()
  for i in "${!detected_devices[@]}"; do
    worker_id="ripper-$((i + 1))"
    device="${detected_devices[$i]}"
    args+=("$worker_id" "$device")
  done
else
  if [[ $# -lt 2 || $# -gt 8 ]]; then
    echo "Usage: ./v2/start-rippers.sh [worker-a device-a [worker-b device-b ...]]" >&2
    echo "Example: ./v2/start-rippers.sh ripper-a /dev/sr0 ripper-b /dev/sr1" >&2
    exit 1
  fi

  if (( $# % 2 != 0 )); then
    echo "You must pass pairs of worker-id and device-path." >&2
    exit 1
  fi

  args=("$@")
fi

declare -a desired_worker_ids=()
for ((i = 0; i < ${#args[@]}; i += 2)); do
  worker_id="${args[$i]}"
  desired_worker_ids+=("$worker_id")
done

if (( ${#desired_worker_ids[@]} > 0 )); then
  python3 - "$QUEUE_DB" "${desired_worker_ids[@]}" <<'PY'
import sqlite3
import sys

db_path = sys.argv[1]
worker_ids = sys.argv[2:]
if not worker_ids:
    raise SystemExit(0)

placeholders = ', '.join('?' for _ in worker_ids)
conn = sqlite3.connect(db_path)
try:
    conn.execute(f"DELETE FROM drives WHERE worker_id IS NOT NULL AND worker_id NOT IN ({placeholders})", tuple(worker_ids))
    conn.execute(f"DELETE FROM workers WHERE id NOT IN ({placeholders})", tuple(worker_ids))
    conn.commit()
finally:
    conn.close()
PY
fi

for ((i = 0; i < ${#args[@]}; i += 2)); do
  worker_id="${args[$i]}"
  device="${args[$((i + 1))]}"
  log_dir="$ROOT_DIR/next/logs/$worker_id"
  mkdir -p "$log_dir"
  nohup bash "$SCRIPT_DIR/run-worker.sh" "$worker_id" "$device" "$log_dir" >"$log_dir/rip-worker.stdout.log" 2>&1 &
  echo "Started $worker_id on $device with logs in $log_dir"
done

echo "Queue database: $QUEUE_DB"
echo "Use ./v2/worker-status.sh to inspect workers and jobs."
