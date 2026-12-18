#!/usr/bin/env bash
set -euo pipefail

STATION_CONFIG="${STATION_CONFIG:-/app/config.toml}"
WORKER_CONTROL_PORT="${WORKER_CONTROL_PORT:-8000}"
TRANSCODE_PORT="${TRANSCODE_PORT:-8088}"
ENABLE_TRANSCODE_WORKER="${ENABLE_TRANSCODE_WORKER:-true}"

echo "Starting Worker Control API on port ${WORKER_CONTROL_PORT}..."
python3 /app/control/control-service.py --port "${WORKER_CONTROL_PORT}" &
CONTROL_PID=$!

WORKER_PID=""
if [[ "${ENABLE_TRANSCODE_WORKER}" == "true" ]]; then
    echo "Starting Transcode Station worker..."
    python3 -m station --config "${STATION_CONFIG}" worker &
    WORKER_PID=$!
fi

cleanup() {
    echo "Shutting down services..."
    [[ -n "${WORKER_PID}" ]] && kill "${WORKER_PID}" 2>/dev/null || true
    kill "${CONTROL_PID}" 2>/dev/null || true
}
trap cleanup TERM INT

echo "Starting Transcode Station dashboard on port ${TRANSCODE_PORT}..."
exec python3 -m station --config "${STATION_CONFIG}" dashboard --port "${TRANSCODE_PORT}"
