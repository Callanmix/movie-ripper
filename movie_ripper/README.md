# Movie Ripper V2

This folder is the shareable, documented next step for the movie-ripper project.

The goal is not a rewrite. The goal is to keep the proven disc-ripping workflow, remove machine-specific assumptions, and move state and decisions into a small set of explicit components.

## Design rules

- Keep the Bash rip worker at the edge where it talks to the optical drive and MakeMKV.
- Move persistent state into SQLite instead of CSV, ad-hoc JSON, and folder conventions.
- Keep human review asynchronous so the drive can keep working.
- Store host paths, secrets, and thresholds in templates instead of hard-coding them in scripts.
- Prefer a few obvious files over a clever layout.

## What lives here

```text
v2/
├── README.md
├── .env.example
├── run-worker.sh
├── start-two-rippers.sh
├── worker-status.sh
├── queue_manager.py
├── runtime/
│   ├── notify-discord.sh
│   ├── rip-cycle.sh
│   └── rip-once.sh
├── config/
│   └── config.example.yaml
└── docs/
    └── migration.md
```

This is intentionally small. It is a staging area for the new contract of the system:

- documented inputs
- documented outputs
- templated configuration
- an implementation order that still works with the current `next/` lane

## Current recommendation

Build V2 in phases:

1. Keep `next/rip-once.sh` as the active rip worker.
2. Remove secrets and host-specific values from the active scripts.
3. Add a SQLite database and write records in parallel with the current logs.
4. Split archive, review, and transcode into background workers only after the database is authoritative.

That path matches how the system already works instead of fighting it.

## Quick start for a fresh machine

1. Copy `.env.example` to `.env` and fill in machine-specific values.
2. Copy `config/config.example.yaml` to `config/config.yaml` and adjust paths and policies.
3. Make sure the host has Docker, MakeMKV access to the optical drive, and any required Blu-ray key material.
4. If you want simultaneous workers, launch them through the V2 wrappers instead of starting a single watcher directly.

## Dual-worker startup

For two independent ripper workers on the same machine:

```bash
cd /home/callanmix/services/movie-ripper
./v2/start-two-rippers.sh ripper-a /dev/sr0 ripper-b /dev/sr1
```

This starts two workers with separate runtime identities and separate log directories.

The wrapper is intentionally expandable. You can pass any number of worker/device pairs, so 3, 4, or 5 drives follow the same pattern without changing the operational design.

## Shared queue

The queue is implemented in [v2/queue_manager.py](v2/queue_manager.py) and keeps a single SQLite-backed source of truth.

It supports:

- registering each worker
- queuing new disc jobs
- claiming a job for a specific worker/device
- releasing a job back to the queue
- recording completions and failures
- showing worker and job state from the same database

This is the point where resource budgeting sits: each worker is registered with a device and a resource budget, and each claim is constrained so a worker cannot hold more than one active job. When the same device is reused, a filesystem lock prevents two worker processes from racing on the same optical drive.

## Worker-aware logging and Discord

The active scripts now respect `MOVIE_RIPPER_WORKER_ID` and `MOVIE_RIPPER_LOG_DIR`.

That means:

- each worker can write to its own log directory
- log lines have a worker tag in the prefix
- Discord notifications are prefixed with `[worker-id]` so you can tell which machine/worker emitted the message
- the shared status view can list all jobs and all workers in one place

## Queue status

To inspect the state of all workers and all queued jobs:

```bash
cd /home/callanmix/services/movie-ripper
./v2/worker-status.sh
```

This is the easiest way to tell the state of one worker vs the other without digging through a single giant log file.

## Shareability checklist

This is now in a good state for a first shareable V2 milestone:

- Secrets are kept in a local `.env` file while example values stay checked in.
- Host paths are configurable through `.env` and config templates rather than being embedded in the rip logic.
- The active rip loop still runs without changing the operator workflow.
- Private Blu-ray key and artifact requirements are documented separately from the public repo.

The private artifact guidance lives in [docs/private-artifacts.md](docs/private-artifacts.md).

## Scope boundary

V2 should start by making the system easier to run, inspect, and migrate.

It should not start by replacing all current scripts with Python services at once. That would increase risk and slow down the actual ripping workflow.