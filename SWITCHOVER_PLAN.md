# Ripper switch-over plan: new app as the sole runner

Date: 2026-12-17, phased execution version 2026-12-17 evening
Goal: bring `services/ripper` (new app) up to full parity with the running
`~/services/movie-ripper/v2`, make it the only runner, then archive and
eventually delete the old files. Headline requirement: **plug in a drive,
see it in the frontend, map it, and start a worker on it** — for several
drives, not just two.

How to use this document:

- Work the phases in order. A phase is done only when its **exit gate**
  passes; do not start cutover work on a phase whose gate failed.
- Every phase ends with one or more git commits (suggested messages are
  listed per phase). Commit working, tested increments — never a phase
  that only exists in uncommitted files.
- Anything marked **needs server** cannot be finished from the laptop copy
  alone: it needs a run on `houseserver` (by Callan, or via the read-only
  `ai-reader` inventory route) and the output brought back here.
- Secrets never enter git: `.env` values, the MakeMKV key, Discord webhook,
  and TMDB key stay on the server. Only key *names* go in `.env.example`.

## Amendment 2026-12-20 — Phase 3 is DB/Library/Health (approved)

Callan approved renumbering late 2026-12-20. **New Phase 3** = canonical
DB (one source of truth) + Jellyfin Movies sync (Jellyfin is the truth
the DB syncs to) + backfill/reconciliation + Library/Lookup/copy-export
+ health surface + read-only Jellyseerr/Radarr/Sonarr integration
(already running; do not duplicate requests/downloads). Full plan with
steps 3.0-3.8, exit gates, scripts, and commits: `docs/PHASE3.md`.
Started 2026-12-20 at step 3.0 (`scripts/phase3-inventory.sh`).
Photo/barcode lookup is parked/commented out. Transcode queue stays
paused until Callan is home (Dec 26).

Phase headings below this amendment still use the OLD numbering until
rewritten. Mapping: old 3 drive manager -> **4**; old 4 dashboard
redesign -> **5** (remaining pages; Library/Lookup/health land in 3);
old 5 rip parity -> **6**; old 6 review merge -> **7**; old 7 transcode
integration/health -> **8** (auto-enqueue + failure tests); old 8
cutover/soak/archive/delete -> **9**.

## Current state (verified 2026-12-17 evening)

- Running v2: host `rip-cycle.sh` workers ripper-1/ripper-2, `jlesage/makemkv`
  container, `whipper-audio` container, review app on :5005 (up), live queue
  DB 158 MB, worker logs 624/666 MB (no rotation).
- New app: dashboard :8088 + control API :8000 running on the server for
  testing only, not yet the runner. Its rip lane is an October snapshot:
  `rip-cycle.sh` 8,650 bytes vs 17,995 on the server, `notify-discord.sh`
  1,127 vs 2,974, no review app, no audio-CD lane, no `db_recorder.py`,
  stale 78 KB queue DB.
- ASUS BC-12D2HT: works when plugged into a **rear** USB port (rip started
  2026-12-17 21:24 MST). The front port/hub path was the fault, not the
  drive. Physical USB topology is part of the design (Phase 3).
- Two drives at once has not worked reliably in a while. Static compose
  `devices:` mappings cannot see a drive plugged in after container start,
  and srN numbering shifts with USB enumeration order. That is the problem
  the drive-manager design must actually solve, not just expose.
- Repo: `services/ripper` is a git repo on branch `main`. `.gitignore` and
  `.env.example` exist but predate this plan (Phase 0 fixes both).

## Target architecture

One compose project, four services, one frontend:

1. **ripper-app** (new code): dashboard + control API + transcode station +
   drive manager. The only thing the user interacts with.
2. **makemkv** (jlesage, sibling container, as today): MakeMKV GUI/con engine,
   key/settings/hooks/private data carried over unchanged.
3. **whipper-audio** (sibling container, as today): audio CD lane.
4. **review** (Phase 2: existing review-app as its own service in the new
   compose; Phase 6: merged into the dashboard, then the service is deleted).

Old `movie-ripper/` tree is archived (tar + checksum, dated) after cutover
soak, then deleted as a separate explicit step. Nothing in the new app may
reference old paths.

## Feature parity guarantees (non-negotiable, verified by test discs)

These must work in the new version exactly as in v2, verified before
cutover — not assumed from code being copied:

- **Discord notifications:** disc detected, rip started, rip complete,
  rip failed, idle reminders (1h/3h/8h/24h), review needed, transcode
  events. Rich embeds preserved, worker tag in every message, links point
  at the new dashboard.
- **TMDB matching** (`TMDB_API_KEY`): title/year lookup, movie vs show
  classification, episode organization, extras/trailers routing, unmatched
  discs go to pending review instead of being misfiled. Poster/metadata in
  the dashboard where available.
- **Audio CD path:** disc-type detection routes audio CDs to whipper,
  MusicBrainz tagging, unknown-disc tagging fallback, output to
  `/mnt/jellyfin/Media/Music`, Discord + DB records like video rips.
- **Review workflow:** pending_review items, file/disc/show detail,
  history, runs — everything review-app :5005 does today.

Parity proof (Phase 5 exit gate): one DVD movie, one TV disc, one audio CD,
one Blu-ray on the ASUS, and one unmatched/problem disc, each end-to-end
with Discord messages, TMDB match (or correct pending-review), DB rows, and
filed output matching v2 behavior.

---

## Phase 0 — Repo hygiene, safety, and discovery

Objective: make the repo safe to commit to, and close the four unknowns
that block later phases. No behavior changes in this phase.

- [x] Restructure this plan into phases with exit gates and commit points.
- [x] `.gitignore` audit: ignore `movie_ripper/output/`, `data/`, runtime
      logs/status/pids, `*.db*`, `.env*` (except `.env.example`), MakeMKV
      config/private artifacts, `__pycache__`. Confirm no secret or media
      file is tracked.
- [x] `.env.example` audit against the real key surface (server list
      obtained 2026-12-17 21:48 MST): every key present, values blank or obviously
      fake, stale paths (`/srv/movie-ripper`, port 5000) corrected to the
      target layout.
- [x] Read-only server inventory script in repo (`scripts/phase0-inventory.sh`):
      v2 tree + hashes, `.env` key names only, `docker ps`/compose state,
      queue DB table counts via python3 sqlite3, drive/USB listing
      (`lsusb`, `/dev/sr*`, `/dev/sg*`, `/dev/disk/by-id`), ports listening.
      Run on the server, bring output back, record findings in this plan.
- [x] Backup procedure written and run 2026-12-17 21:42 MST: live queue DB
      (158 MB) and MakeMKV `config/` backed up with checksums before any
      change; restore verified into a scratch location.
- [x] Source-of-truth decision recorded: this repo (origin/main) is
      canonical; deploy = push, then git pull + compose build on server.
      Original item: this repo is canonical; define how
      code reaches the server (git pull / rsync / image build) so the laptop
      copy and the server test deployment cannot drift. Version the compose.
- [x] Open questions answered or explicitly deferred with a default:
      total drive target (default 4), USB power (direct rear ports or
      powered hub), review merge vs separate (default merge, Phase 6),
      transcode swap manual vs auto (default manual until soak data),
      archive retention before deletion.

Exit gate: inventory output reviewed; `.env` key list, `docker ps` state,
and DB counts known; backups exist with checksums; `git status` clean
except intended Phase 0 files.
Commits: `docs: restructure switchover plan into gated phases`,
`chore: audit gitignore and env example for switchover`,
`feat(scripts): add read-only phase 0 server inventory`.

## Phase 1 — Fresh v2 baseline import

Objective: replace the October snapshot with the code that is actually
running. Do not patch the snapshot file by file.

- [x] Fresh copy of server `movie-ripper/v2` exported to laptop `incoming/` 2026-12-17 (87 KB tarball, exclusions verified by listing); staging copy into `movie_ripper/` pending commit. Original item: (excluding `output/`,
      `next/logs/`, `*.db*`, `.env`, `__pycache__`, MakeMKV private data)
      becomes the new `movie_ripper/` baseline. (Needs server copy.)
- [x] Hash-verify the same-size files (sizes match incoming export; git staging confirmed) (queue_manager, classify, finalize,
      completeness, preview, start scripts) against server hashes from
      Phase 0; record any that differ despite equal size.
- [x] Confirm the imported tree contains what the snapshot lacked:
      review-app, audio-CD lane (`rip-audio-cd`, whipper/cdrdao config,
      `tag-unknown-audio-rip`), `lib/db_recorder.py`,
      `lib/preflight-capacity.py`, current `rip-cycle.sh` /
      `rip-once-core.sh` / `notify-discord.sh` / `run-worker.sh`.
- [x] Line-ending normalization (`.gitattributes`: shell/Python LF) so
      Windows checkout cannot break scripts in the container.
- [ ] Existing test suite run against the imported baseline; failures
      recorded as pre-existing vs introduced.

Exit gate: new tree diffs clean against server v2 except intended,
documented changes; test results recorded.
Commits: `feat(ripper): import fresh v2 baseline from server`,
`chore: normalize line endings for shell and python`.

## Phase 2 — Compose and container foundation

Objective: one compose project that can host everything, with hardware,
ownership, and paths correct before new features are built on it.

- [x] Services drafted in compose (full profile, not deployed): `ripper-app`, `makemkv` (jlesage, pinned tag
      `v26.12.1` or newer deliberately), `whipper-audio`, `review`
      (:5005, image built once with deps — no pip install on start).
- [ ] Canonical output tree: reconcile makemkv `./output` vs review
      `./v2/output` into one layout with `pending_review`,
      `partial_recovery`, extras, and library destinations explicit.
- [ ] UID/GID ownership across ripper-app (1000), whipper (1000:24),
      makemkv (PUID/PGID), review, host `callanmix`, Jellyfin: no
      root-owned output; every stage can move the previous stage's files.
- [ ] Transcode hardware: `/dev/dri/renderD128` with correct group
      permissions for VAAPI; thermal sensor access (`/sys` hwmon) or a
      documented fallback when the guard cannot read temperature.
- [ ] `.env` surface wired through compose: TMDB, Discord webhook/embeds,
      file-manager and review URLs, movies/shows/music bases, MakeMKV
      container/timeouts, audio settings. No hardcoded host paths.
- [ ] Port inventory, no conflicts, LAN-only unless auth is added:
      5005 review, 8000 control, 8088 dashboard, MakeMKV GUI, file manager.
      Control API start/stop must not be reachable unauthenticated beyond LAN.
      Dashboard binds `0.0.0.0` in-container (fix `127.0.0.1` in config).
- [ ] Dependency pinning: makemkv/whipper image tags, review/dashboard
      Python deps; update procedure documented.
- [x] Entrypoint supervision: dashboard, control API, transcode worker,
      and rip workers supervised and restarted; clean shutdown kills
      children (fix the `exec`/trap issue); stale worker cleanup on boot
      (today: 3 rip-cycle processes for 2 workers).

Exit gate: `docker compose up` on the server (test deployment, v2 still
the runner) brings all four services up healthy; a file created by each
container is writable by the others; dashboard reachable on LAN.
Commits: `feat(compose): four-service layout with canonical output tree`,
`fix(entrypoint): supervise services and shut down cleanly`,
`chore: pin container images and python dependencies`.

## Phase 3 — Drive manager: plug in, see it, map it, run it

Objective: the core new work. Several drives, hot-plugged, frontend-mapped.

- [ ] **Hotplug spike first:** prove makemkv and whipper containers can use
      a drive plugged in after container start — `/dev` bind mount plus
      device cgroup rules for optical block (major 11) and sg (major 21).
      If the jlesage image does not tolerate it, fallback is a controlled
      container restart from the frontend when a new drive is mapped.
      Do not build UI on an unproven mechanism. (Needs server.)
- [ ] **Discovery:** drive-manager polls `/dev/sr*` + `/dev/disk/by-id` +
      `/sys` (or udev events); records stable identity (by-id path,
      vendor/model/serial), current srN, paired sgN (via
      `/sys/class/scsi_generic`), capabilities (CD/DVD/Blu-ray), tray/disc
      state, first/last seen.
- [ ] **Registry:** `drives` table in the queue DB: id, stable_id, label,
      role (video/audio/both), worker_id, state
      (discovered/mapped/running/missing), physical port note, last_seen.
      srN is runtime state, never identity — USB enumeration order must
      not reassign workers.
- [ ] **Worker model:** one worker per mapped drive, launched by the
      control API with identity via environment (`MOVIE_RIPPER_WORKER_ID`,
      `RIP_DEVICE`, log/output dirs) — fixing the current bug where the API
      passes positional args `rip-cycle.sh` ignores. Per-drive lock so two
      workers can never claim one device. One agreed `status.json`
      location/format the dashboard actually reads (fix `.status.json` vs
      `status.json` split).
- [ ] **Physical layer:** label rear ports, prefer direct rear ports or a
      powered hub, record which physical port each mapped drive uses,
      frontend alert (not silent stall) when a mapped drive vanishes.
- [ ] **Log rotation:** per-worker logs capped/rotated (today 624/666 MB).
- [ ] Drive API endpoints (list/map/unmap/start/stop/restart/eject) with
      tests; no SSH or compose edits to add a drive.

Exit gate: plug in a spare DVD drive while everything runs → it appears in
the API/frontend within seconds → map + start → rip a disc while ripper-1
keeps working. Unplug → shows missing, no crash; replug remaps by stable
ID. Repeat to at least 3 concurrent drives.
Commits: `feat(drives): discovery and stable-id registry`,
`fix(workers): pass identity via environment and unify status file`,
`feat(drives): hotplug device access for makemkv and whipper`,
`feat(api): drive map/start/stop/eject endpoints`.

## Phase 4 — Dashboard redesign

Objective: one polished frontend replacing the plain transcode-only page.
Dark-first, poster/artwork-forward where TMDB provides it, responsive for
phone use at the drive shelf, no raw `/dev` paths in the normal flow.

- [ ] **Overview:** every drive/worker at a glance (state, current disc,
      progress, ETA), transcode now/queue, space saved, alerts.
- [ ] **Drives:** discovered/mapped/missing, map + label + role,
      start/stop/restart, eject, physical port note, last seen. (Phase 3 UI.)
- [ ] **Queue:** rip and transcode queues, priorities, reorder/pause.
- [ ] **Review:** pending items with poster, candidate matches, one-tap
      file/rename/reject; disc/file/show detail (full merge in Phase 6).
- [ ] **History / Runs:** past rips/encodes, success/failure, sizes,
      times, searchable by title.
- [ ] **Shows / Library:** series organization state, episode gaps,
      recently added to Jellyfin.
- [ ] **Logs:** per-worker live tail with level filter.
- [ ] **Settings:** transcode profiles, schedule window, thermal limits,
      Discord toggles, drive roles, TMDB/Discord connection status (keys
      masked) — persisted, not hand-edited `config.toml` only.
- [ ] Consistent status color system across rip/transcode/review;
      progress with ETA everywhere work happens; empty states that say
      what to do next ("Insert a disc in Ripper 2").

Exit gate: drive mapping and transcode control fully doable from the new
dashboard on a phone; review surface at least links through to :5005
until Phase 6.
Commits: one per page/section, e.g. `feat(dashboard): overview and drives pages`,
`feat(dashboard): queue, history, and logs pages`,
`feat(dashboard): settings with persisted config`.

## Phase 5 — Rip lane parity

Objective: prove the new runner rips exactly like v2, including all
parity guarantees above.

- [ ] Current server scripts wired in the new compose: `rip-cycle.sh`
      (audio routing, tray autoclose, eject guard, disc-token, failure
      descriptions), `rip-once-core.sh` (capacity preflight, partial
      eject), `notify-discord.sh` (rich embeds), `run-worker.sh` (sg
      auto-detect), `inspect-disc.sh`, `organize-series.sh`,
      `stop-rippers.sh`, `worker-status.sh`.
- [ ] `lib/db_recorder.py` and `lib/preflight-capacity.py` wired; every
      rip writes discs/rips/titles/media_items/review_items rows.
- [ ] Audio CD lane end-to-end: detection routing, whipper config,
      MusicBrainz + unknown-disc tagging, Music output, sg mapping derived
      from the drive registry instead of hardcoded sg0/sg2/sg3.
- [ ] Output routing preserved: pending_review, partial_recovery, extras,
      series organization, completeness check, preview/contact sheet.
- [ ] Discord + TMDB verified live: embeds, worker tags, dashboard links,
      match/classify/organize, unmatched → pending review.
- [ ] Capacity/cleanup: preflight before rip; pending-review and
      partial-recovery aging report; DB growth watch (158 MB today).

Exit gate: the five test discs (DVD movie, TV disc, audio CD, Blu-ray on
ASUS, problem disc) each produce the same outputs, DB rows, Discord
messages, and review items as v2. Any failure blocks cutover.
Commits: `feat(rip): wire v2 rip lane into new compose`,
`feat(rip): audio cd lane via drive registry`,
`feat(rip): discord embeds and tmdb matching parity`.

## Phase 6 — Review merge

Objective: retire the separate review app without losing its workflow.

- [ ] Merge review pages (dashboard, queue, disc, files, history, runs,
      shows) into the main dashboard (Phase 4 Review section completed).
- [ ] Discord message links updated to new dashboard URLs; old :5005
      links redirect or are retired knowingly.
- [ ] Review service removed from compose only after verification.

Exit gate: a disc needing review can be reviewed and filed entirely from
the new frontend; everything :5005 did is verified present.
Commits: `feat(review): merge review workflow into dashboard`,
`chore(compose): retire standalone review service`.

## Phase 7 — Transcode integration and health

Objective: rip → transcode → Jellyfin with no manual steps, and alerts
when anything stalls.

- [ ] Rip completion auto-enqueues finalized library files (scan on
      completion + periodic rescan), not only manual scan of
      `/mnt/jellyfin/Media/Movies`.
- [ ] Station safeguards kept: nightly window, thermal pause, verify
      codec/duration/audio, no-gain keeps original, dry-run swap with
      originals archived. Swap policy per Phase 0 decision.
- [ ] Resource budget: transcode yields to ripping and other server apps
      (Immich, game server); concurrency cap 1 encode unless measurements
      say otherwise. Measure 2–3 concurrent rips + transcode for I/O
      contention (shared USB controller/output disk); set limits from data.
- [ ] Jellyfin library scan trigger after finalize and after transcode
      swap (API or documented manual step).
- [ ] Health/alerting with Discord + cooldown: stale worker heartbeat,
      mapped drive missing, disk space below threshold (output and
      `/mnt/jellyfin`), container down, transcode queue stuck.
- [ ] Failure-recovery tests: power loss / container restart mid-rip and
      mid-transcode, drive unplugged mid-rip, disk full during finalize.
      Partial files quarantined, DB consistent, worker resumes or fails
      cleanly with a Discord message.

Exit gate: rip a DVD in the evening → appears in transcode queue unaided →
encodes in window → verified → swapped or held per policy → visible in
Jellyfin. Failure tests pass.
Commits: `feat(transcode): auto-enqueue on rip completion`,
`feat(health): discord alerts for stalls and missing drives`,
`test: failure recovery for mid-rip and mid-transcode faults`.

## Phase 8 — Cutover, soak, archive, delete

Objective: new app is the sole runner; old files archived, then deleted
as a separate explicit step.

- [ ] Freeze: stop v2 workers at a disc boundary; final DB backup;
      record in-flight/pending-review items.
- [ ] Point new compose at live DB, `.env`, MakeMKV config, output/library
      mounts. Start new app; map drives from the frontend; start workers.
- [ ] Soak: only the new app for 1–2 weeks or N discs, including at least
      one audio CD and one review case. Rollback = stop new, restart v2
      from untouched tree + DB backup.
- [ ] Runbook finished and stored with the code: start/stop everything,
      add a drive, recover a stuck worker, restore DB/config from backup,
      roll back to v2. Written for future-me.
- [ ] Archive old tree: tar `movie-ripper/` (excluding output media and
      giant logs, or truncating logs), checksum, dated archive location
      recorded here. MakeMKV config/private artifacts kept in new tree.
- [ ] Delete old files only after soak + archive verified. Docs updated:
      README matches reality, `development.md` rewritten or removed,
      `DOCKER_FIX_SUMMARY` and stale AI summaries deleted.

Exit gate: new app sole runner through soak; archive checksum verified;
deletion done as its own commit/step, not bundled with cutover.
Commits: `docs: runbook for cutover, rollback, and drive recovery`,
`chore: archive v2 tree after soak` (record only; archive lives outside git).

## Risks

- jlesage MakeMKV image + `/dev` bind mount + cgroup rules: untested;
  Phase 3 spike must prove hotplug before UI is built on it.
- USB power: several bus-powered drives on one hub may brown out; prefer
  powered hub / powered adapters, direct rear ports (proven 2026-12-17).
- Laptop/server drift until Phase 0 deploy path is real.
- Live DB is 158 MB and actively written; never test against it directly —
  copies only until Phase 8.

## Out of scope

- Tailscale/remote access changes; Jellyfin itself; NAS/backup project;
  re-ripping or re-transcoding the existing library beyond the station queue.


## Phase 0 findings (2026-12-17 21:42 MST)

- Backup verified at `/home/callanmix/ripper-backups/20261217-214245/`:
  live v2 queue DB 159,125,504 bytes / 16 tables, stale October DB
  77,824 bytes / 12 tables, three config archives, SHA256SUMS recorded.
- Live DB counts: discs 720, rips 789, imported_runs 789,
  imported_artifacts 11,408, imported_csv_rows 610, events 125,417,
  live_event_keys 125,171, drives 2, workers 2; files/media_items/
  review_items/titles/jobs/transcode_jobs all 0. The events tables are
  why the DB is 159 MB — Phase 7 DB-growth watch is real.
- Drives: Matshita UJ8E0 = sr0, ASUS BC-12D2HT = sr1, ASUS sg device is
  now sg4 (compose assumed sg3) — enumeration shift confirmed live.
- Ports listening: 5005 review, 8000 control, 8010, 8088 dashboard.
- Server tree also contains `next/` and `old/` generations, a nested
  `v2/.git`, MakeMKV `config/` with private data, `.bak-*` files, and
  multi-GB test VOBs under `old/tests/`. Phase 1 import must take only
  `v2/` code and exclude `.git`, `config/`, logs, `*.bak*`, `*.db*`,
  `.env`, and output.
- Env keys (callanmix run): root `movie-ripper/.env` is the superset
  (36 keys incl. MAKEMKV_SG_DEVICE/_B, archive/extras/trailers/jellyfin
  dirs, worker id/name); `v2/.env` is a 29-key subset plus LOG_ROOT.
  No music-base key exists — audio output path is not env-driven today.
  `services/ripper/.env` does not exist on the server yet.
- Docker (callanmix run): ripper-service healthy, 8088 + 8010->8000
  (host 8000 belongs to Portainer — that is why control maps to 8010);
  makemkv jlesage v26.12.1 up 3 days, GUI ports 5800/5900 not published
  to host; whipper-audio up 3 days; review-app python:3.11-slim up
  7 days on 5005. Phase 0 exit gate met.

Phase 1 baseline committed by Callan 2026-12-17 evening; imported tree verified against incoming export (sizes match, review-app/audio/db_recorder present). Phase 2 files prepared same evening: four-service compose behind `full` profile, review Dockerfile, supervised entrypoint, dashboard 0.0.0.0, .dockerignore, docs/PHASE2.md checklist. Not deployed; v2 still runner.

Phase 2 deploy prep: scripts/phase2-prepare-env.sh creates server services/ripper/.env from v2 env (values stay on server, prints key names only); scripts/phase2-check-boundary.sh reports mid-rip state read-only.
