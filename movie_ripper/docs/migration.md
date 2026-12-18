# Migration Plan

This document maps the current live lane to the first practical V2 milestones.

## Why this migration path

The current `next/` lane already has the hard parts of the workflow:

- drive detection
- MakeMKV execution
- inspection-first manifests
- classification and review routing
- fallback recovery
- notifications

That means V2 should begin by cleaning interfaces and moving state, not by replacing the rip logic first.

## Current anchors

- `start-ripper.sh`: bootstraps containers and the active watcher
- `docker-compose.yml`: MakeMKV container and review app runtime
- `next/rip-once.sh`: primary orchestration script
- `next/config/classifier.conf`: current rule thresholds
- `next/README.md`: live-lane operational notes

## Phase 1: make the current lane shareable

Target outcome: another user can understand the runtime contract without reading the whole rip script.

Required changes:

- Move secrets into `.env`
- Move host paths into `.env` or `config.yaml`
- Keep example files in git
- Document required private Blu-ray artifacts separately from public code

## Phase 2: add SQLite without changing operator workflow

Target outcome: the system still runs from the current rip loop, but authoritative state starts to exist outside log files.

Add tables for:

- discs
- rips
- titles
- media_items
- files
- review_items
- transcode_jobs
- events
- workers
- drives

Keep writing existing logs during this phase.

## Phase 3: separate post-rip work

Target outcome: rip, archive, review, and transcode stop being one synchronous chain.

Order:

1. rip worker writes final validated rip state
2. archive step stores originals
3. transcode jobs are queued
4. review items are created for ambiguous cases
5. background workers process queued work

The disc should be ejectable before transcodes finish.

## Phase 4: shrink the Bash surface

Keep Bash only where it has a real advantage:

- device detection
- container invocation
- MakeMKV execution
- host-level eject and recovery commands

Move these concerns out of the rip script over time:

- persistent state updates
- metadata normalization
- duplicate decisions
- review queue bookkeeping
- dashboard-facing summaries

## Suggested first code changes after this scaffold

1. Remove the embedded TMDB key from `next/rip-once.sh` and read it from environment.
2. Replace hard-coded media root paths with config-backed variables.
3. Add a tiny database adapter that can record a disc, a rip attempt, and an event.
4. Update the live lane to dual-write logs plus database rows.

That is enough to start V2 without breaking the existing workflow.