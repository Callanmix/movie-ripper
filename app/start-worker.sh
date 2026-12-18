#!/bin/bash
# Start a ripper worker with API-controlled lifecycle
set -euo pipefail

WORKER_ID="${1:-}"
PORT="${2:-}"
DEVICE="${3:-/dev/sr0}"
LOG_DIR="${4:-}"
CONFIG_FILE="${5:-/app/config.toml}"

if [[ -z "$WORKER_ID" || -z "$PORT" ]]; then
    echo "Usage: start-worker.sh <worker_id> <port> [device] [log_dir] [config]"
    exit 1
fi

# Parse environment file if exists
ENV_FILE="${MOVIE_RIPPER_ENV_FILE:-/app/movie_ripper/.env}"
if [[ -f "$ENV_FILE" ]]; then
    set -a && . "$ENV_FILE" && set +a
fi

# Default values from env or command line
RIP_DEVICE="${DEVICE:-${RIP_DEVICE:-/dev/sr0}}"
OUTPUT_ROOT="${MOVIE_RIPPER_OUTPUT_ROOT:-/ripper/output/$WORKER_ID}"
QUEUE_DB="${MOVIE_RIPPER_QUEUE_DB:-/app/movie_ripper/system/database/media-ripper-queue.db}"

# Create output and log directories with proper ownership
mkdir -p "$(dirname "$OUTPUT_ROOT")" "$LOG_DIR"
chown -R "$(id -u):$(id -g)" "$OUTPUT_ROOT" 2>/dev/null || true
chmod -R 755 "$OUTPUT_ROOT"

# Start the worker in background with PID tracking
PID_FILE="$LOG_DIR/worker.pid"
STATUS_FILE="$LOG_DIR/status.json"

{
    echo "Starting $WORKER_ID on port $PORT..."
    
    # Launch rip-cycle.sh and capture PID
    nohup \
        bash /app/movie_ripper/runtime/rip-cycle.sh \
            "$WORKER_ID" \
            "$RIP_DEVICE" \
            "$LOG_DIR" \
            &>> "$LOG_FILE:-$WORKER_ID.log" \
            &
    
    WORKER_PID=$!
    echo "$WORKER_PID" > "$PID_FILE"
    
    # Set up watchdog for process monitoring
    trap 'if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        kill "$(cat "$PID_FILE")" 2>/dev/null || true
        echo "{\"worker\": \"$WORKER_ID\", \"status\": \"stopped\"}" > "$STATUS_FILE"
    fi' EXIT
    
    # Write initial status
    cat > "$STATUS_FILE" << EOF
{
    "worker": "$WORKER_ID",
    "port": $PORT,
    "status": "starting",
    "pid": $WORKER_PID,
    "device": "$RIP_DEVICE",
    "output": "$OUTPUT_ROOT",
    "log": "$(basename "$LOG_FILE:-$WORKER_ID.log")"
}
EOF

    echo "Worker $WORKER_ID started (PID: $WORKER_PID)"
}
