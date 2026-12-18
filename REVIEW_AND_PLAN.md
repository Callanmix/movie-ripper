# Local AI Review & Remediation Plan

This document reviews the work produced by the local AI model in `ripper/` and tracks the steps to turn it into a clean, independent, buildable, and testable application and Docker environment.

---

## Part 1: What the Local AI Model Got Wrong

### 1. Git Repository & Version Control
- **Embedded `.git` directory:** `movie_ripper/` was copied with its own `.git/` folder, causing the root `ripper/` repository to treat `movie_ripper` as a submodule/gitlink instead of tracking its files directly.
- **Uncommitted & messy working tree:** Left uncommitted edits in `.gitignore`, uncommitted edits in `movie_ripper/`, and untracked directories (`config/`, `docs/`, `src/`, `tests/`).
- **Broken edit in `movie_ripper/runtime/rip-cycle.sh`:** Deleted lines 260–270 (the `if [[ -f "$RIP_ONCE_SCRIPT" ]]; then ... bash "$RIP_ONCE_SCRIPT" "$@" &` block), leaving an unmatched `fi` and breaking the rip loop.

### 2. Directory Structure & File Duplication
- **Conflicting overlapping layouts:** Files were copied into multiple places without removing or consolidating duplicates:
  - `transcode-station/transcode-station/` (double-nested) alongside a partial `transcode/` directory missing `station/`.
  - `movie_ripper/runtime/` and `queue_manager.py` duplicated into `src/runtime/`, `src/control/queue_manager.py`, and root `queue_manager.py`.
  - `movie_ripper/control/` partially duplicated into `app/`.
- **Docs don't match reality:** `docs/MIGRATION_COMPLETE.md` and `docs/README.md` describe a `server-inspection/` layout (`bin/Dockerfile`, `src/station/`, `/api/v1/workers`, `/api/v1/jobs`) that does not exist in the repo.

### 3. `Dockerfile` & `docker-compose.yml` (Will Not Build or Run)
- **Broken `COPY` paths & syntax in `Dockerfile`:**
  - `COPY ./station /app/station` fails because `./station` does not exist at the repo root (it was at `transcode-station/transcode-station/station`).
  - Inline `#` comments on `COPY` lines (`COPY ./.env.example /app/movie_ripper/.env  # ...`) are treated by Docker as literal source paths.
  - `COPY app/*.sh /app/movie_ripper/control/ 2>/dev/null || true` uses shell redirection inside a `COPY` instruction, which fails `docker build`.
  - `CMD ["bash", """\ ... """]` uses invalid Python triple-quotes inside a Dockerfile JSON array.
- **Missing runtime dependencies & services:**
  - `python3-flask` (required by `station/dashboard.py`) is missing from `Dockerfile`.
  - `transcode-station` worker (`python3 -m station worker`) is never started—only `dashboard` is in `CMD`.
  - `makemkvcon` (used by `rip-once-core.sh`) is not installed or documented as a requirement/mount, and no optical/GPU device passthrough (`/dev/sr0`, `/dev/dri`) is configured in `docker-compose.yml`.
- **`docker-compose.yml` errors:**
  - Invalid YAML on `healthcheck.test`: `test: ["CMD", "curl", "-f", "http://localhost:5000/health"] || "exit 0"`.
  - Port mismatch: exposes `5000:5000` for the dashboard while `station` defaults to `8088`.
  - Volume mount bug: `./system/database/media-ripper-queue.db` does not exist on the host (the DB is in `movie_ripper/system/database/`), so Docker would create a directory instead of a SQLite file.
  - Overlapping mounts: `./transcode/input:/transcode` conflicts with `./transcode/output:/transcode/output` and `TRANSCODE_INPUT=/transcode/input`.

### 4. Control Service & Tests
- **Double-launch bug in `app/control-service.py`:** `POST /api/workers/start` runs `rip-cycle.sh` via `subprocess.run(...)` and then launches it a second time via `subprocess.Popen(...)`.
- **Fake placeholder tests:** `tests/api/test_control_api.py` only asserts hardcoded dicts (`expected_response = {"status": "healthy"}`) without importing or calling any real code or HTTP endpoint.
- **False completion claims:** `PHASE_1_SUMMARY.md`, `WORKER_CONTROL_INTEGRATION_SUMMARY.md`, and `docs/MIGRATION_COMPLETE.md` mark checklists as complete and "Ready for deployment" despite the build and runtime failures above.

---

## Part 2: Remediation Plan & Progress

- [x] **Step 1: Audit & Review** — Documented all findings in `REVIEW_AND_PLAN.md`.
- [x] **Step 2: Clean Git Repo & Unified Directory Structure**
  - Restored broken `movie_ripper/runtime/rip-cycle.sh` edit and removed nested `movie_ripper/.git`.
  - Consolidated into a single-source layout (`station/`, `movie_ripper/`, `app/`, `config/`, `tests/`, `docs/`).
  - Removed duplicate/partial folders (`transcode/`, `transcode-station/`, `src/`, `movie_ripper/control/`, `movie_ripper/next/`).
  - Updated `.gitignore` and removed misleading AI summary docs.
- [x] **Step 3: Fix Control Service & Entrypoint Scripts**
  - Fixed `app/control-service.py` double-launch bug, added worker ID validation, safe PID-based stop/restart, and env-configurable paths.
  - Added `app/entrypoint.sh` to run the control API, optional transcode worker, and station dashboard cleanly.
- [x] **Step 4: Fix `Dockerfile`, `docker-compose.yml`, & Configs**
  - Fixed all `Dockerfile` syntax, `COPY` paths, `python3-flask` dependency, CRLF stripping, and `ENTRYPOINT`.
  - Fixed `docker-compose.yml` YAML syntax, port mappings (`8088` dashboard, `8000` control API), and volume mounts.
- [x] **Step 5: Real Tests & Documentation Update**
  - Replaced placeholder tests in `tests/api/test_control_api.py` with real HTTP API tests against `app/control-service.py`.
  - Fixed broken AI-generated tests in `tests/unit/test_queue_manager.py`, `tests/unit/test_utils.py`, and `tests/integration/test_full_workflow.py` (37/37 tests passing via `unittest`).
  - Updated `docs/README.md` to match the final directory layout, ports (`8088` / `8000`), and API endpoints.
