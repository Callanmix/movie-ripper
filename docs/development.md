# Development Guide

## Project Structure

```
server-inspection/
├── bin/                     # Docker build artifacts
│   └── Dockerfile
├── config/                  # Configuration templates
│   └── config.example.yaml
├── docs/                    # Documentation files
├── src/                     # Source code
│   ├── control/            # Worker control service
│   │   └── queue_manager.py
│   ├── runtime/            # Movie ripper scripts
│   └── station/            # Transcode station code
├── tests/                   # Test suite
│   ├── api/                # API endpoint tests
│   ├── unit/               # Unit tests for modules
│   └── integration/        # End-to-end workflow tests
├── .env.example            # Environment variables template
└── .gitignore              # Git ignore rules
```

## Development Workflow

### 1. Initialize Database

```bash
python src/control/queue_manager.py init_db /path/to/database.db
```

This creates all required tables for job tracking.

### 2. Register Workers

```bash
curl -X POST http://localhost:8000/api/v1/workers \
  -H "Content-Type: application/json" \
  -d '{
    "worker_id": "ripper-worker-1",
    "device_path": "/dev/sr0",
    "hostname": "homeserver"
  }'
```

### 3. Create Rip Job

```bash
curl -X POST http://localhost:8000/api/v1/jobs \
  -H "Content-Type: application/json" \
  -d '{
    "disc_id": "disc-1",
    "priority": 100,
    "worker_name": "ripper-worker-1"
  }'
```

## Version Control

### Commit Conventions

Use semantic commit messages:

```bash
# Fix database initialization logic
git commit -m "fix: ensure init_db idempotent on re-run"

# Add worker registration endpoint  
git commit -m "feat: add POST /api/v1/workers endpoint"

# Update error handling for disc mount failures
git commit -m "refactor: simplify disc mount error path"

# Update documentation for new API endpoints
git commit -m "docs: add worker control API examples"
```

### Pre-commit Checklist

Before committing:
- [ ] Run unit tests: `pytest tests/unit/`
- [ ] Check code style with formatter (if configured)
- [ ] Update relevant documentation
- [ ] Add changelog entries if needed

## Build Process

### Development Build

For local development without Docker:

```bash
# Install dependencies
pip install -r requirements.txt

# Start control service directly
python src/control/control-daemon.py
```

### Docker Build

```bash
docker-compose build
docker-compose up -d
```

Access dashboard at `http://localhost:8000`.

## API Endpoints

### Control Service (port 8000)

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/v1/workers` | POST | Register worker process |
| `/api/v1/jobs` | GET/POST | Queue management |
| `/health` | GET | Health check |

### Transcode Station (port 5000)

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/` | GET | Dashboard home |
| `/jobs` | GET/POST | Job management |

## Debugging

### Enable Logging

Set environment variables:

```bash
export DEBUG=1
python src/control/queue_manager.py
```

### Database Inspection

Connect to SQLite database directly:

```bash
sqlite3 /path/to/database.db ".tables"
sqlite3 /path/to/database.db "SELECT * FROM workers;"
```

### Worker Status Check

```bash
curl http://localhost:8000/api/v1/workers \
  -H "Content-Type: application/json" | jq .
```

## Configuration

Environment variables override config.toml:

| Variable | Default | Description |
|----------|---------|-------------|
| `WORKER_CONTROL_PORT` | 8000 | Worker control API port |
| `RIPPER_PROCESSED` | ./ripper/processed | Output directory |
| `TRANSCODE_OUTPUT` | ./transcode/output | Transcoded output |

See `.env.example` for all available variables.

## Troubleshooting

### Database Locked Error

```bash
# Close any connections, then vacuum
sqlite3 <db>.db "VACUUM"
```

### Worker Won't Start

Check control service:
```bash
curl http://localhost:8000/health
```

### Disc Not Detected

Verify device path in config matches actual drive:
```bash
ls -la /dev/sr*  # Check if optical drive exists
```
