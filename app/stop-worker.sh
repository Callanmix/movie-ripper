#!/bin/bash
# Stop a ripper worker by ID or PID
set -euo pipefail

WORKER_ID="${1:-}"
FORCE="${2:-false}"

if [[ -z "$WORKER_ID" ]]; then
    echo "Usage: stop-worker.sh <worker_id|pid> [force]"
    exit 1
fi

STOPPED=false

# Try to find and stop by various methods
for pattern in "/app/movie_ripper/runtime/rip-cycle.*/$WORKER_ID.log" \
                "$WORKER_ID"/rip-cycle.log \
                "$WORKER_ID"/worker-state.txt; do
    
    if [[ -f "$pattern" ]]; then
        # Extract PID from log or pidfile
        PID_FILE="$pattern/.pid"
        if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
            echo "Stopping worker $WORKER_ID (PID: $(cat "$PID_FILE"))..."
            kill "$(cat "$PID_FILE")" 2>/dev/null || true
            sleep 2
            if [[ "$FORCE" == "true" ]]; then
                kill -9 "$(cat "$PID_FILE")" 2>/dev/null || true
            fi
            
            # Update status file
            STATUS_FILE="$pattern/../status.json"
            if [[ -f "$STATUS_FILE" ]]; then
                cat > "$STATUS_FILE" << EOF
{
    "worker": "$(basename "$WORKER_ID"),
    "port": 0,
    "status": "stopped",
    "pid": 0
}
EOF
            fi
            STOPPED=true
            break
        fi
    fi
done

# If not found by worker ID, try stopping by process name pattern
if [[ "$STOPPED" == "false" ]]; then
    echo "Looking for processes matching $WORKER_ID..."
    PROCS=$(pgrep -af "$WORKER_ID" 2>/dev/null || true)
    
    if [[ -n "$PROCS" ]]; then
        echo "Found processes:"
        echo "$PROCS" | while read line; do
            PID=$(echo "$line" | awk '{print $1}')
            kill "$PID" 2>/dev/null || true
        done
        sleep 2
        if [[ "$FORCE" == "true" ]]; then
            pgrep -af "$WORKER_ID" 2>/dev/null | while read line; do
                PID=$(echo "$line" | awk '{print $1}')
                kill -9 "$PID" 2>/dev/null || true
            done
        fi
        STOPPED=true
    else
        echo "No running process found for worker: $WORKER_ID"
    fi
fi

if [[ "$STOPPED" == "true" ]]; then
    echo "Worker $WORKER_ID stopped."
else
    echo "Could not stop worker $WORKER_ID"
fi
