#!/bin/bash
set -euo pipefail

echo "Stopping V2 ripper workers..."

# Stop the V2 workers started with start-rippers.sh or run-worker.sh.
pkill -f 'v2/run-worker.sh' || true
pkill -f 'v2/start-rippers.sh' || true
pkill -f 'v2/start-two-rippers.sh' || true
pkill -f 'rip-worker.stdout.log' || true

# Stop the legacy / active ripper paths still running in the repo.
pkill -f 'next/rip-cycle.sh' || true
pkill -f 'next/rip-once.sh' || true
pkill -f 'monitor-rip.sh' || true
pkill -f 'rip-cycle.sh' || true
pkill -f 'rip-once.sh' || true
pkill -f 'rip-watcher.sh' || true

# Killing host scripts does not stop makemkvcon inside the container.
docker exec "${MAKEMKV_CONTAINER_NAME:-makemkv}" pkill -9 -f makemkvcon >/dev/null 2>&1 || true

sleep 1
if pgrep -af 'v2/run-worker.sh|v2/start-rippers.sh|v2/start-two-rippers.sh|rip-cycle|rip-once|monitor-rip|rip-watcher' >/dev/null 2>&1; then
  echo "Some ripping processes may still be running:"
  pgrep -af 'v2/run-worker.sh|v2/start-rippers.sh|v2/start-two-rippers.sh|rip-cycle|rip-once|monitor-rip|rip-watcher'
else
  echo "All ripping workers stopped."
fi
