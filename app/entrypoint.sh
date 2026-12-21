#!/usr/bin/env bash
set -uo pipefail

STATION_CONFIG="${STATION_CONFIG:-/app/config.toml}"
WORKER_CONTROL_PORT="${WORKER_CONTROL_PORT:-8000}"
TRANSCODE_PORT="${TRANSCODE_PORT:-8088}"
ENABLE_TRANSCODE_WORKER="${ENABLE_TRANSCODE_WORKER:-true}"
ENABLE_CANONICAL_SYNC="${ENABLE_CANONICAL_SYNC:-true}"

pids=()
cleanup() {
    echo "Shutting down services..."
    for pid in "${pids[@]:-}"; do
        [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true
    done
}
trap 'cleanup; exit 0' TERM INT

echo "Starting Worker Control API on port ${WORKER_CONTROL_PORT}..."
python3 /app/control/control-service.py --port "${WORKER_CONTROL_PORT}" &
pids+=($!)

if [[ "${ENABLE_TRANSCODE_WORKER}" == "true" ]]; then
    echo "Starting Transcode Station worker..."
    python3 -m station --config "${STATION_CONFIG}" worker &
    pids+=($!)
fi

if [[ "${ENABLE_CANONICAL_SYNC}" == "true" ]]; then
    echo "Starting canonical auto-sync (Jellyfin/backfill/health/alerts)..."
    python3 -m canonical scheduler &
    pids+=($!)
fi

echo "Starting Transcode Station dashboard on port ${TRANSCODE_PORT}..."
python3 -m station --config "${STATION_CONFIG}" dashboard --port "${TRANSCODE_PORT}" &
pids+=($!)

# If any supervised process exits, stop the rest and exit with its code
# so compose restart policy brings the container back whole.
wait -n "${pids[@]}"
code=$?
echo "A supervised process exited with code ${code}; shutting down."
cleanup
exit "$code"
