# Worker Control System

## Overview

The Worker Control System provides API-based management of ripper workers, integrated directly into the container infrastructure. This allows frontend dashboards to control worker lifecycle (start, stop, restart, status) without direct shell access.

## Architecture

```
┌─────────────────────────────────────────┐
│         Frontend Dashboard              │
│          (browser/API client)           │
└──────────────┬──────────────────────────┘
               │ HTTP/REST API
┌──────────────▼──────────────────────────┐
│ Worker Control Daemon (Port 8000)       │
│ ┌───────────────────────────────────┐   │
│ │ /api/workers/status                │   │
│ │ /api/workers/start                 │   │
│ │ /api/workers/stop                  │   │
│ │ /api/workers/restart               │   │
│ └───────────────────────────────────┘   │
└──────────────┬──────────────────────────┘
               │ Status Files + PIDs
┌──────────────▼──────────────────────────┐
│ Ripper Workers (Ports 5001, 5002, etc) │
│ Running rip-cycle.sh in detached mode   │
└─────────────────────────────────────────┘
```

## Endpoints

### GET `/api/workers/status`
Returns list of all registered workers with their current status.

**Response:**
```json
{
  "workers": [
    {
      "worker": "worker-1",
      "status": "running",
      "pid": 12345,
      "port": 5001,
      "device": "/dev/sr0",
      "output": "/ripper/output/worker-1"
    }
  ],
  "count": 2
}
```

### POST `/api/workers/start`
Start a new ripper worker.

**Request Body:**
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

**Request Body:**
```json
{
  "worker": "my-worker"
}
```

### POST `/api/workers/restart`
Restart a worker (stops then starts).

**Request Body:**
```json
{
  "worker": "my-worker"
}
```

### GET `/health`
Health check endpoint.

**Response:**
```json
{
  "status": "ok"
}
```

## File Structure

Worker state is persisted in Docker volumes:

```
./system/
├── workers/          # Status files (.status.json per worker)
├── pids/             # PID files for process tracking
└── .env.example      # Environment template
```

These are mounted to:
- `/app/workers/status` in container
- `/app/workers/pids` in container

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

The included `worker-status.html` provides a web dashboard that:
- Displays all workers with their status
- Shows port, device, output paths
- Provides start/stop/restart buttons
- Auto-refreshes every 5 seconds
- Shows recent log output

Access at: `http://<container-ip>:8000`

## Control Scripts (Shell Fallback)

For direct shell access or scripting outside the API:

- `/app/movie_ripper/control/start-worker.sh` - Start a worker
- `/app/movie_ripper/control/stop-worker.sh` - Stop a worker  
- `/app/movie_ripper/control/restart-worker.sh` - Restart a worker
- `/app/movie_ripper/control/get-worker-status.sh` - Check status

These are mounted from container and can be used via `docker exec`.

## Volume Persistence

Worker state is persisted across container restarts:
- Worker status files in `./system/workers`
- PID files in `./system/pids`
- Worker logs in `/app/next/logs/` (volume not shown but recommended)

This ensures workers can be restarted cleanly and their state is preserved.

## Security Notes

- Control API listens on all interfaces (0.0.0.0:8000) - expose only if needed
- Consider reverse proxy or authentication for production use
- Worker output directories should have appropriate permissions
