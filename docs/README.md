# Unified Transcode Station + Movie Ripper

This repository combines **Transcode Station** (HEVC transcoding + web dashboard) and **Movie Ripper** (optical disc ripping + queue management + worker control API) into a single, self-contained Docker application.

## Directory Layout

```text
ripper/
├── app/                     # Container entrypoint & Worker Control HTTP API
│   ├── control-service.py
│   ├── entrypoint.sh
│   └── *.sh                 # Worker helper scripts
├── config/                  # Example environment templates
├── docs/                    # Documentation
├── movie_ripper/            # Disc ripping runtime scripts & queue manager
├── station/                 # Transcode Station Python package
├── system/                  # Persistent worker status & PID directories
├── tests/                   # Unit, API, and integration tests
├── config.toml              # Transcode Station configuration
├── Dockerfile               # Unified container image
└── docker-compose.yml       # Standalone compose definition
```

## Quick Start

```bash
docker compose build
docker compose up -d
```

- **Transcode Station Dashboard:** `http://localhost:8088`
- **Worker Control API:** `http://localhost:8000`

On a Linux host with an optical drive and VA-API GPU, uncomment the `devices:` block in `docker-compose.yml` (`/dev/dri` and `/dev/sr0`).

## Worker Control API (`:8000`)

| Endpoint | Method | Description |
|---|---|---|
| `/health` | `GET` | Health check (`{"status": "ok"}`) |
| `/api/workers/status` | `GET` | List tracked ripper workers and control daemon |
| `/api/workers/start` | `POST` | Start a worker (`{"worker": "ripper-1", "device": "/dev/sr0"}`) |
| `/api/workers/stop` | `POST` | Stop a worker (`{"worker": "ripper-1"}`) |
| `/api/workers/restart` | `POST` | Restart a worker (`{"worker": "ripper-1"}`) |

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
