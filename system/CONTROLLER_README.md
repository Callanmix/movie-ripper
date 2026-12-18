# Worker Control API Integration Guide

## Summary of Changes

The container infrastructure now includes an integrated worker control service for managing ripper workers via HTTP API. This allows frontend dashboards to control worker lifecycle without direct shell access.

### Files Modified/Created:

1. **Dockerfile** - Updated with:
   - New COPY commands for control scripts and daemon (from `app/` directory)
   - Port 8000 exposure
   - ENTRYPOINT to launch control service before station dashboard

2. **docker-compose.yml** - Updated with:
   - Port 8000 mapping for worker control API
   - Volume mounts for `/app/workers/status` and `/app/workers/pids`
   - Added `WORKER_CONTROL_PORT` environment variable

3. **New Files in `app/`**:
   - `control-service.py` - Worker control HTTP API server
   - Shell scripts (`*.sh`) - Fallback for direct worker control
   - `.env.example` - Control service configuration template

## Control Service Endpoints

### GET `/health`
Health check endpoint.

**Response:**
```json
{"status": "ok"}
```

### GET `/api/workers/status`
Returns status of all managed workers.

**Response:**
```json
{
  "workers": [
    {
      "worker": "control-daemon",
      "status": "running",
      "pid": 12345,
      "type": "service"
    },
    {
      "worker": "disc-ripper-1",
      "status": "running",
      "pid": 67890,
      "port": 5001,
      "device": "/dev/sr0",
      "output": "/ripper/output/disc-ripper-1",
      "log": "rip-cycle.log"
    }
  ],
  "count": 2
}
```

### POST `/api/workers/start`
Start a new ripper worker.

**Request:**
```json
{
  "worker": "my-worker",
  "port": 5001,
  "device": "/dev/sr0"
}
```

**Response:**
```json
{
  "worker": "my-worker",
  "action": "started",
  "log_dir": "/app/next/logs/my-worker",
  "status_file": "/app/next/logs/my-worker/.status.json"
}
```

### POST `/api/workers/stop`
Stop a running worker.

**Request:**
```json
{
  "worker": "my-worker"
}
```

### POST `/api/workers/restart`
Restart a worker (stop then start).

**Request:**
```json
{
  "worker": "my-worker"
}
```

## Volume Persistence

Worker state is persisted in Docker volumes:

- `./system/workers` → `/app/workers/status` - Status files per worker
- `./system/pids` → `/app/workers/pids` - PID files for process tracking

These files are created by the control service and used to track worker lifecycle across container restarts.

## Usage Examples

### Start a Worker via API

```bash
curl -X POST http://localhost:8000/api/workers/start \
  -H "Content-Type: application/json" \
  -d '{"worker": "disc-ripper", "port": 5001}'
```

### Check Worker Status

```bash
curl http://localhost:8000/api/workers/status
```

### Stop a Worker

```bash
curl -X POST http://localhost:8000/api/workers/stop \
  -H "Content-Type: application/json" \
  -d '{"worker": "disc-ripper"}'
```

## Dashboard Integration

Access the control API dashboard at `http://<container-ip>:8000`

The dashboard provides:
- Real-time worker status display
- Start/Stop/Restart buttons
- Recent log output visibility
- Auto-refresh every 5 seconds

## Control Scripts (Fallback)

For direct shell access or external scripts:

```bash
# Start a worker directly
docker exec ripper-service bash /app/movie_ripper/control/start-worker.sh worker1 5001 /dev/sr0

# Check status
docker exec ripper-service bash /app/movie_ripper/control/get-worker-status.sh

# Stop worker
docker exec ripper-service bash /app/movie_ripper/control/stop-worker.sh worker1
```

## Testing the Setup

Before deploying, verify:

1. **Build and run container:**
   ```bash
   docker-compose build
   docker-compose up -d
   ```

2. **Test health endpoint:**
   ```bash
   curl http://localhost:8000/health
   ```

3. **Check initial status:**
   ```bash
   curl http://localhost:8000/api/workers/status
   ```

4. **Start a test worker:**
   ```bash
   curl -X POST http://localhost:8000/api/workers/start \
     -H "Content-Type: application/json" \
     -d '{"worker": "test-worker", "port": 5003}'
   ```

5. **Verify worker in status:**
   ```bash
   curl http://localhost:8000/api/workers/status
   ```

## Architecture Overview

```
┌─────────────────────────────────────────────────┐
│              Frontend Dashboard                  │
│           (browser, mobile app, etc.)            │
└──────────────────┬──────────────────────────────┘
                   │ HTTP/REST API calls
┌──────────────────▼──────────────────────────────┐
│   Worker Control Daemon (Port 8000)              │
│   ├─ /health                                     │
│   ├─ /api/workers/status                         │
│   ├─ /api/workers/start                          │
│   ├─ /api/workers/stop                           │
│   └─ /api/workers/restart                        │
└──────────────────┬──────────────────────────────┘
                   │ Status files + PIDs
┌──────────────────▼──────────────────────────────┐
│ Ripper Workers (Ports 5001, 5002, etc)          │
│ Running rip-cycle.sh with status tracking        │
└─────────────────────────────────────────────────┘
```

## Migration Notes

This integration:
- ✅ Preserves existing file organization in movie_ripper subdirectories
- ✅ Maintains all configuration files and source code integrity
- ✅ Enables both transcoding and movie ripper functionality in unified container
- ✅ Provides frontend-controllable worker management via API
- ✅ Includes shell scripts for fallback/direct control

The system is backward compatible - existing workers continue to work, and the new control API runs as a background service managed by the container entrypoint.
