# Movie Ripper Database Source of Truth Plan

**Goal:** Make `system/database/media-ripper-queue.db` the authoritative structured record for discs, processing jobs, rip attempts, events, titles, output files, reviews, and transcodes. Keep raw logs/manifests as immutable evidence, with database records pointing to them.

**Project:** `/home/callanmix/services/movie-ripper/v2`  
**Database:** `system/database/media-ripper-queue.db`  
**Status:** Not started

## Working rules

- [ ] Treat a job as a request to process a disc and each retry as a separate rip attempt. Never overwrite a failed attempt with a later result.
- [ ] Store queryable structured facts in columns and preserve unexpected details in JSON and raw artifacts.
- [ ] Preserve raw run logs and manifests; record their path, type, size, and SHA-256 in the database.
- [ ] Apply schema changes through versioned, repeatable migrations with a tested backup and rollback path.
- [ ] During cutover, compare database state with existing files before removing any file-based source of state.

## Phase 0 - Inventory and baseline

- [ ] Confirm current deployed code, service units, worker scripts, queue manager, review app, and upgrade-package versions.
- [ ] Back up the live SQLite database and verify that the backup opens and passes `PRAGMA integrity_check`.
- [ ] Record the live schema, indexes, foreign-key settings, SQLite version, row counts, and database pragmas.
- [ ] Inspect existing rows for missing/duplicate disc identifiers, orphaned relationships, malformed JSON, and inconsistent statuses.
- [ ] Trace every current read and write of jobs, runs, events, status files, manifests, CSV/history files, and output files.
- [ ] Document current identity rules: how disc IDs are calculated, when they are available, and how labels are used.
- [ ] Record baseline counts and sample histories so migration reconciliation has known expected results.

**Exit criteria:** Current data and workflows are documented; a verified backup and a list of migration risks exist.

## Phase 1 - Agree on canonical model and lifecycle

- [ ] Define canonical relationships: `disc -> job -> rip attempt -> titles -> files`.
- [ ] Define event associations to job, attempt, disc, and worker, with stable chronological ordering.
- [ ] Define the lifecycle and allowed status/outcome transitions for jobs and rip attempts.
- [ ] Define duplicate semantics separately for disc identity, exact file identity, and media/content identity.
- [ ] Define which fields are required, nullable, indexed, unique, or retained only as JSON/artifacts.
- [ ] Define how partial success, retry, skip, duplicate, needs-review, cancellation, and worker interruption are represented.
- [ ] Review the minimum first release scope: reliable disc identity, job/attempt history, event links, and file records.

**Exit criteria:** A reviewed schema proposal and status-transition table are ready before migration code is written.

## Phase 2 - Versioned schema and migration

- [ ] Add a schema migration mechanism and record the current schema version in the database.
- [ ] Add/normalize first-class disc identity and timestamps/counters where justified by the inventory.
- [ ] Add explicit job-to-disc and rip-attempt-to-job/disc/worker/drive relationships.
- [ ] Promote queried attempt facts from JSON: outcome, failure details, timing, tool/script versions, command/config snapshot, and output counts.
- [ ] Add explicit job/rip/disc links and sequence numbers to events.
- [ ] Add title fields needed for queries while retaining complete MakeMKV title metadata.
- [ ] Add file lineage to rip/title/media item, path and relative path, size, checksum algorithm/value, and verification status.
- [ ] Generalize artifact records for event streams, MakeMKV logs, manifests, stdout/stderr, summaries, and verification reports.
- [ ] Add inspection and classification records/fields, including result and error details.
- [ ] Add drive identity fields that distinguish a physical drive from a changing device path.
- [ ] Add foreign keys, uniqueness constraints, and indexes only after existing data passes preflight checks.
- [ ] Make migrations safe to rerun or fail atomically without leaving a partially migrated database.
- [ ] Test upgrade and rollback against a copy of the production database; verify row counts and integrity.

**Exit criteria:** Migration succeeds on a database copy, preserves existing records, and passes integrity and relationship checks.

## Phase 3 - Database-backed write path

- [ ] Make job creation and queue/claim/release transitions transactional in the database.
- [ ] Make each worker create a rip-attempt record tied to its job, disc, worker, and physical drive.
- [ ] Write lifecycle events to the database with stable sequence numbers and timestamps.
- [ ] Record inspection results, MakeMKV titles, classification, and failures in structured records.
- [ ] Record output files after creation with exact paths, sizes, and SHA-256 checksums.
- [ ] Record review decisions and resolutions, including the reason and source event/title where available.
- [ ] Record effective tool, script, commit, and configuration details for each attempt.
- [ ] Ensure retries create new attempts and never erase prior results.
- [ ] Preserve raw logs/manifests and register each as a hashed artifact associated with the job/attempt.
- [ ] Define recovery for worker/process crashes so stale claimed/running work can be reconciled without duplicate attempts.
- [ ] Add database error handling that fails visibly and does not silently report success when a required write fails.

**Exit criteria:** A controlled rip produces a complete, internally linked database history plus preserved raw artifacts.

## Phase 4 - Database-backed read paths

- [ ] Move dashboard queue and worker/job summaries to database queries; keep ephemeral live telemetry clearly separate if it cannot be persisted.
- [ ] Move run/rip history and detail pages to jobs, attempts, titles, files, events, and artifact records.
- [ ] Move review queue and review history to database-backed records.
- [ ] Make duplicate checks use the canonical disc identifier and database constraints.
- [ ] Make file inventory and provenance queries use file records; reconcile external moves/renames explicitly.
- [ ] Add operational queries for discs seen, attempts per disc, last outcome, worker/drive history, files created, and failure stage.
- [ ] Keep artifact links usable from the UI so raw evidence remains inspectable.

**Exit criteria:** Normal operational views derive structured state from the database and can link to supporting evidence.

## Phase 5 - Historical import and reconciliation

- [ ] Inventory legacy `runs.ndjson`, per-run event streams, status/result/summary JSON, title manifests, logs, CSVs, and existing output files.
- [ ] Build idempotent importers that preserve original run IDs and source paths where possible.
- [ ] Import only relationships supported by evidence; flag ambiguous disc/title/file matches for review.
- [ ] Store hashes and sizes for imported artifacts and files where practical.
- [ ] Compare imported totals and sample histories with the Phase 0 baseline.
- [ ] Report and resolve duplicate identities, orphan records, conflicting outcomes, and unlinked artifacts.
- [ ] Re-run the importer to confirm it does not duplicate rows or alter resolved history.

**Exit criteria:** Historical records are reconciled, exceptions are documented, and repeated import is safe.

## Phase 6 - Cutover and operations

- [ ] Deploy the migration and database writer with a verified backup and rollback procedure.
- [ ] Run a limited pilot and compare database results against existing run files and logs.
- [ ] Switch dashboard, review, and history reads to the database after reconciliation passes.
- [ ] Monitor database write failures, stale jobs, missing artifacts, file/checksum mismatches, and migration errors.
- [ ] Confirm backup scheduling, retention, restore procedure, and integrity checks for the live database.
- [ ] Retire legacy files as state authorities only after the agreed observation period; retain them as historical evidence.
- [ ] Update deployment/runbook documentation and record the cutover date and schema version.

**Exit criteria:** The database is the authoritative structured state, restore is demonstrated, and legacy state is no longer required for normal operation.

## Later enhancements

- [ ] Add TV episode identity and title-to-episode mapping.
- [ ] Add explicit extra/trailer/menu classification at title/file level.
- [ ] Add transcode source-to-destination lineage and encoder/configuration history.
- [ ] Add file verification history and detect external moves or changes.
- [ ] Add richer drive firmware/performance metrics and media fingerprints.
- [ ] Add content-level duplicate scoring without conflating alternate releases.

## Decision log

| Date | Decision | Notes |
|---|---|---|
|  |  |  |

## Risks and open questions

- [ ] Confirm whether SQLite is accessed only on one host or concurrently over a network filesystem; choose transaction/locking and backup strategy accordingly.
- [ ] Confirm whether every disc type has a stable, repeatable identifier before making `disc_id` mandatory.
- [ ] Decide how file records stay accurate when users or library-management tools move/rename outputs outside the ripper.
- [ ] Decide how long to keep legacy logs and state files after cutover.
- [ ] Confirm the exact live schema and deployed code before finalizing column names or migration order.

