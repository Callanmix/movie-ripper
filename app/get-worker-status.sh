#!/bin/bash
# Get status of a ripper worker
set -euo pipefail

WORKER_ID="${1:-}"

if [[ -z "$WORKER_ID" ]]; then
    echo "Usage: get-worker-status.sh <worker_id|path>"
    echo ""
    echo "Examples:"
    echo "  get-worker-status.sh worker-1        # Check specific worker"
    echo "  get-worker-status.sh /app/next/logs/ # Check all workers in directory"
    exit 0
fi

echo_worker_status() {
    local log_dir="$1"
    local worker_name=""
    
    # Extract worker name from path
    if [[ "$log_dir" == */* ]]; then
        worker_name="$(basename "$log_dir")"
    else
        worker_name="$WORKER_ID"
    fi
    
    echo "=================================================="
    echo "Worker: $worker_name"
    echo "Path: $log_dir"
    
    # Check status file
    STATUS_FILE="$log_dir/.status.json"
    if [[ -f "$STATUS_FILE" ]]; then
        echo "Status file exists:"
        cat "$STATUS_FILE" 2>/dev/null || echo "(unreadable)"
        echo ""
        
        # Extract key info from status file
        local port status pid device output log
        
        port=$(python3 -c "import json,sys; d=json.load(open('$STATUS_FILE')); print(d.get('port','N/A'))" 2>/dev/null || echo "unknown")
        status=$(python3 -c "import json,sys; d=json.load(open('$STATUS_FILE')); print(d.get('status','unknown'))" 2>/dev/null || echo "unknown")
        pid=$(python3 -c "import json,sys; d=json.load(open('$STATUS_FILE')); print(d.get('pid','N/A'))" 2>/dev/null || echo "unknown")
        device=$(python3 -c "import json,sys; d=json.load(open('$STATUS_FILE')); print(d.get('device','N/A'))" 2>/dev/null || echo "unknown")
        
        echo "Port:     $port"
        echo "Status:   $status"
        echo "PID:      $pid"
        echo "Device:   $device"
        
        # Check if process is actually running
        if [[ -n "$pid" && "$pid" != "0" && "$pid" != "unknown" ]]; then
            if kill -0 "$pid" 2>/dev/null; then
                echo "Running:  YES (PID $pid)"
            else
                echo "Running:  NO (process dead)"
            fi
        else
            # Try process name based search
            if pgrep -f "rip-cycle.*$worker_name" > /dev/null 2>&1; then
                pid=$(pgrep -f "rip-cycle.*$worker_name" | head -1)
                echo "Running:  YES (found via pgrep, PID: $pid)"
            else
                echo "Running:  NO"
            fi
        fi
        
    else
        # No status file, try process detection
        echo "No status file found. Checking processes..."
        
        PROCS=$(pgrep -af "rip-cycle.sh.*$worker_name" 2>/dev/null || true)
        if [[ -n "$PROCS" ]]; then
            echo "Process(es) found:"
            echo "$PROCS"
            pid=$(echo "$PROCS" | head -1 | awk '{print $1}')
            if kill -0 "$pid" 2>/dev/null; then
                echo "Running: YES (PID $pid)"
            else
                echo "Running: NO (process dead)"
            fi
        else
            echo "No running process found for worker: $worker_name"
        fi
    fi
    
    # Show recent log output
    LOG_FILE="$log_dir/rip-cycle.log"
    if [[ -f "$LOG_FILE" ]]; then
        echo ""
        echo "--- Recent Log (last 10 lines) ---"
        tail -n 10 "$LOG_FILE" 2>/dev/null || echo "(unreadable)"
    fi
    
    echo "=================================================="
}

# Handle directory paths or individual workers
if [[ "$WORKER_ID" == */* ]]; then
    # Directory path - scan all subdirectories
    echo "Scanning directory: $WORKER_ID"
    for dir in "$WORKER_ID"/*/; do
        if [[ -d "$dir" ]]; then
            workercache_name="$(basename "$dir")"
            log_file="$dir/rip-cycle.log"
            
            # Skip hidden directories
            if [[ ! "$workercache_name" =~ ^\. ]]; then
                echo_worker_status "$dir"
            fi
        fi
    done
    
    # Also check for workers without subdirs
    for dir in "$WORKER_ID"/.status.json; do
        if [[ -f "$dir" ]]; then
            log_dir="$(dirname "$dir")"
            workercache_name="$(basename "$log_dir")"
            echo_worker_status "$log_dir"
        fi
    done
    
else
    # Single worker (path or just name)
    echo "Checking status for: $WORKER_ID"
    WORKER_DIR="$WORKER_ID"
    
    # Try various possible locations
    for candidate in \
        "/app/next/logs/$WORKER_ID" \
        "/ripper/output/$WORKER_ID/logs" \
        "$WORKER_ID"; do
        
        if [[ -d "$candidate" ]]; then
            log_file="$candidate/rip-cycle.log"
            status_file="$candidate/.status.json"
            
            echo_worker_status "$candidate"
            break
        fi
    done
    
    # If not found, show error
    if [[ ! -d "/app/next/logs/$WORKER_ID" ]]; then
        echo "Could not find worker: $WORKER_ID"
        echo "Expected at: /app/next/logs/$WORKER_ID"
    fi
fi
