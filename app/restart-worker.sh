#!/bin/bash
# Restart a ripper worker by ID - stop then start cleanly
set -euo pipefail

WORKER_ID="${1:-}"
FORCE="${2:-false}"

if [[ -z "$WORKER_ID" ]]; then
    echo "Usage: restart-worker.sh <worker_id|path>"
    exit 1
fi

echo "Restarting worker: $WORKER_ID..."

# Stop the worker first (use existing stop script)
STOP_SCRIPT="/app/movie_ripper/control/stop-worker.sh"
if [[ -f "$STOP_SCRIPT" ]]; then
    bash "$STOP_SCRIPT" "$WORKER_ID" true  # Force stop
    echo "Worker stopped, waiting 3 seconds..."
    sleep 3
fi

# Now start the worker
START_SCRIPT="/app/movie_ripper/control/start-worker.sh"
if [[ -f "$START_SCRIPT" ]]; then
    bash "$START_SCRIPT" "$WORKER_ID"
    echo "Worker restarted successfully."
else
    # Fallback: directly call rip-cycle.sh
    LOG_DIR="$(dirname "$WORKER_ID")/logs"
    if [[ -d "$LOG_DIR" ]]; then
        rip_bin="/app/movie_ripper/runtime/rip-cycle.sh"
        device="${RIP_DEVICE:-/dev/sr0}"
        
        # Kill any existing process for this worker
        pkill -f "rip-cycle.sh.*$WORKER_ID" 2>/dev/null || true
        sleep 1
        
        # Start fresh
        "$rip_bin" "$WORKER_ID" "$device" "$LOG_DIR" >> "$LOG_DIR/rip-cycle.log" 2>&1 &
        
        # Update status file
        echo "restart-complete" > "$LOG_DIR/restart-marker.txt"
    fi
fi

echo "Restart sequence complete."
