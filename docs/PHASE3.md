# Phase 3 — one source of truth: canonical DB + Jellyfin Movies sync + Library/Lookup + health

Date: 2026-12-20
Status: APPROVED by Callan 2026-12-20 late evening; STARTED same night at step 3.0; first inventory run reviewed, step 3.0 CLOSED 2026-12-20 23:56 MST (inventory re-run, no blockers). Step 3.1 CLOSED 2026-12-20 23:59 MST (committed 34a2746, server init/check OK). Steps 3.2-3.7 backend built same night (awaiting commit + server dry-runs). Transcode queue stays paused until Callan
is home (Dec 26); nothing in this phase unpauses it.

## Why this becomes the next phase

Original numbering had Phase 3 = drive manager, Phase 4 = dashboard.
This plan inserts the database/library/health work as the new Phase 3
and shifts drive manager to Phase 4, because:

- The drive registry, review state, queue, and history all need the
  canonical DB first; building them on the current split DBs means
  rework.
- Drive-manager acceptance needs Callan home physically plugging drives
  in. DB/Jellyfin/library work can be prepared and largely verified
  without touching discs.
- Library + Lookup + copy-lists is the first visible daily-use win.

Renumbering map (amendment added to SWITCHOVER_PLAN.md 2026-12-20; phase headings below that amendment in that file still use old numbering until rewritten):
old 3 drive manager -> 4; old 4 dashboard redesign -> 5 (remaining
pages; Library/Lookup/Overview-health land in Phase 3); old 5 rip parity
-> 6; old 6 review merge -> 7; old 7 transcode integration/health -> 8
(auto-enqueue + failure tests; health surface itself lands in Phase 3);
old 8 cutover/soak/archive/delete -> 9.

## Decisions locked for this phase

- **One source of truth in the app DB.** The dashboard, lookup, review,
  queue, and history read one canonical SQLite database. No feature
  reads station.db, the old queue DB, folders, or Jellyfin directly at
  page-load time.
- **Jellyfin Movies is the truth the DB syncs to** for the movie
  library: if Jellyfin Movies lists it, the DB says it is in the
  library; if Jellyfin stops listing it, the DB marks it
  missing-from-Jellyfin (history kept, never silently deleted).
- **Existing stack stays:** Jellyseerr, Radarr, and Sonarr already run.
  This app does not duplicate requests or downloads. It integrates
  read-only: health, status badges, and deep links out.
- **Photo/barcode lookup stays parked** (commented out in
  DASHBOARD_AND_DB_PLAN.md). Typed lookup only in this phase.
- **Movies first.** Schema supports shows/music, but sync scope and
  truth claims in this phase cover Jellyfin Movies only. Shows remain
  unscanned by the transcoder; Sonarr is health/link only for now.

## Who wins when sources disagree

| Question | Winner | Notes |
| --- | --- | --- |
| Is this movie in the playable library? | Jellyfin Movies | DB syncs to it; disappearance = tombstone flag |
| Title/year/poster/provider IDs (TMDB/IMDb) | Jellyfin | TMDB only fills gaps, never overwrites |
| Library file path / media streams / date added | Jellyfin | Path mapping host<->container recorded once |
| Disc provenance, rip history | App DB | From queue DB discs/rips + future rip recorder |
| Review state / pending decisions | App DB | Imported from folders, then DB-owned |
| Transcode state / profile / job history | App DB | Imported/bridged from station.db until it retires |
| Owned physical disc / keep / sell pile | App DB | Imported lists with source tags |
| Requested / wanted | Jellyseerr | Read-only badge + link; no duplicate wishlist workflow |
| Monitored / download queue (movies) | Radarr | Read-only badge + link |
| Monitored / download queue (shows) | Sonarr | Read-only badge + link; shows library sync is later |

Every imported fact carries provenance (source + timestamp + confidence)
so a wrong match can be found and undone.

## Steps within the phase

Each step: dry-run/report before writes where data is involved,
idempotent re-runs, tests, one commit per step. Scripts follow the
existing pattern: Muse prepares, Callan runs on the server, output
pasted back. Secrets stay in server .env; only key names in git/docs.

### 3.0 Inventory + safety gate

- Inventory existing stack: Jellyfin, Jellyseerr, Radarr, Sonarr URLs,
  ports, versions, API-key env names (values never printed), library
  names/paths, path mappings (host vs container).
- Confirm Jellyfin Movies library ID and item count via API; record as
  the sync baseline. October's 650-movie list is stale reference only.
- Fresh backups of queue DB + station.db with checksums; restore test
  into scratch. Confirm transcode queue still paused.
- Exit: inventory report reviewed; no unknown API/path blockers.
- Script: `scripts/phase3-inventory.sh` (read-only).
- Commit: `docs(phase3): inventory existing stack and sync baseline`.

### 3.1 Canonical schema + DB layer

- One SQLite DB: WAL mode, foreign keys on, migrations table, FTS5
  full-text index for lookup.
- Tables: `media_items`, `files`, `discs`, `rips`, `jobs` (unified
  rip/transcode/review/sync), `review_items`, `drives` (registry shape
  now, manager in Phase 4), `owned_discs`, `sync_runs`, `events`
  (audit, summarized — no full-log ingestion), `settings`,
  `health_checks` (latest state + history).
- Unique constraints on Jellyfin item ID, TMDB ID per type, file path;
  provenance/confidence columns on imported facts.
- DB layer with backup/restore + integrity check commands; unit tests
  against fixture DBs, never the live DBs.
- Exit: migrations apply cleanly to a scratch DB; backup/restore proven.
- Commit: `feat(db): canonical schema, migrations, and backup tooling`.

### 3.2 Jellyfin Movies sync (the truth feed)

- Server-side API client (key in .env, never sent to browser): paginated
  full sync of Movies library — item ID, title, year, provider IDs,
  path, media streams, date added, poster/backdrop references.
- Poster proxy + local cache with resizing: dashboard serves cached
  art; no API keys in browser, fast phone grid, placeholder for missing.
- Matching: Jellyfin item ID first, TMDB ID second, mapped path third,
  normalized title+year last at low confidence. Ambiguous same-title /
  remake cases reported, never auto-merged.
- Tombstones: item vanished from Jellyfin -> `missing_in_jellyfin`
  flag + sync report entry; history and files records retained.
- Duplicates: multiple Jellyfin items for one TMDB ID kept as separate
  file versions, flagged in report and UI.
- Dry-run mode prints create/update/tombstone/ambiguous counts and a
  sample diff before any write. Second consecutive run must report
  zero changes (idempotence proof).
- Exit: DB movie count and IDs match Jellyfin Movies exactly; dry-run
  then real sync report reviewed; re-run is a no-op.
- Script: `scripts/phase3-jellyfin-sync.sh` (dry-run default).
- Commit: `feat(sync): jellyfin movies sync with tombstones and poster cache`.

### 3.3 Backfill everything else into the one DB

- station.db: 8,616 probed files -> `files` + transcode job states
  (including Dec 20 test encodes), linked to media items by path/TMDB.
- Queue DB: discs/rips/events imported; metadata_json parsed for TMDB
  IDs; rips linked to items/files where evidence supports it.
- Filesystem: pending_review / partial_recovery / review folders ->
  `review_items`; library presence cross-check.
- Owned-disc lists -> `owned_discs` with source tags (HAVE / rip pile /
  sell pile); conflicts reported, not overwritten.
- TMDB enrichment only for gaps Jellyfin left (poster/overview/IMDb ID).
- Reconciliation report as the acceptance gate: counts per source;
  matched/unmatched/duplicate/ambiguous; Jellyfin items with no file
  record; files not in Jellyfin; orphan review items; unlinked
  transcode jobs; missing files.
- Exit: report reviewed with Callan; ambiguities resolved or explicitly
  accepted; lookup answers spot-checked on known traps (e.g. Crash
  1996 vs 2004).
- Script: `scripts/phase3-backfill.sh` (dry-run default) +
  `scripts/phase3-reconcile-report.sh`.
- Commit: `feat(db): backfill station, queue, review, and owned-disc data`.

### 3.4 Keep it current (sync jobs + write-through)

- Scheduled Jellyfin Movies sync (interval in settings) + manual
  Sync-now; `sync_runs` records counts/errors/duration; stale-sync
  threshold feeds health surface. Failed sync keeps last good snapshot
  and says so in UI.
- After rip finalize or transcode swap: trigger Jellyfin library scan,
  then sync, so new/changed movies appear without manual steps.
- Transcode bridge: station worker writes job state through to the
  canonical DB (or a sync import runs until station.db retires at
  cutover). Review decisions and rip recorder target the canonical DB
  from here on; old DBs become read-only history.
- Exit: a test change (fixture or one real finalize/swap when home)
  flows Jellyfin -> DB -> dashboard with no manual DB edits; killing
  Jellyfin API access produces a stale warning, not wrong data.
- Commit: `feat(sync): scheduled sync, scan trigger, and write-through bridge`.

### 3.5 Library + Lookup + copy/export UI

- Library page: poster grid / compact list toggle, filters (source
  DVD/Blu-ray, resolution, transcode status, review status, year,
  recently added, duplicates, missing-from-Jellyfin), sort, counts that
  match Jellyfin Movies.
- Global search on every page (FTS5 fuzzy): status badges — In
  Jellyfin / Pending review / Transcoding / Owned disc not ripped /
  In sell pile / Requested (Jellyseerr) / Monitored (Radarr) /
  Possible match / Not found with TMDB candidates linking out to
  Jellyseerr for requests.
- Detail drawer: poster, year, TMDB/IMDb/Jellyfin links, file/codec/
  audio/subtitle summary, rip + transcode history, review state,
  actions (copy title, open in Jellyfin/Radarr/Jellyseerr).
- Copy/export: visible/filtered/all; plain "Title (Year)", CSV, TSV,
  JSON download; clipboard fallback for plain-HTTP LAN.
- Dark-first, poster-forward, phone-friendly; HTMX + Tailwind/DaisyUI
  on the existing Python backend unless 3.0 inventory says otherwise.
- Exit: on a phone, lookup answers for owned/ripped/requested/not-found
  titles are correct against Jellyfin; copied list count matches the
  filtered view and Jellyfin count for All.
- Commits: `feat(dashboard): library poster grid and filters`,
  `feat(dashboard): global lookup with status badges`,
  `feat(dashboard): copy and export lists`.

### 3.6 Health surface

- Collectors (read-only, timeouts, last-checked timestamps):
  app containers (app/makemkv/whipper/review), Jellyfin, Jellyseerr,
  Radarr, Sonarr (API health + queue counts + health warnings),
  drives present/missing vs registry, worker heartbeats, transcode
  queue state/stuck detection, disk space (library + output + staging),
  temperature vs thermal guard, DB integrity + backup age, Jellyfin
  sync staleness, pending-review age/count.
- Overview health strip + Health section: traffic-light cards, plain-
  English issue text, "what to do / open" action or deep link, small
  history (last checks / sparkline) per check.
- Discord alerts with cooldown for: service down, mapped drive missing,
  worker heartbeat stale, disk below threshold, sync stale/failed,
  queue stuck, backup overdue. No alert spam; recovery message too.
- Simulated-failure tests: point a collector at a dead port / stale
  timestamp and verify card + alert behavior without breaking real
  services.
- Exit: every card shows real state with fresh timestamps; simulated
  failures surface correctly; no false reds during a normal evening.
- Commit: `feat(health): service, drive, disk, sync, and backup health surface`.

### 3.7 Existing-stack integration polish

- Deep links from detail drawer and health cards into Jellyfin,
  Jellyseerr, Radarr, Sonarr item pages where IDs allow.
- Lookup badges from Jellyseerr requests and Radarr monitored state
  matched by TMDB ID; Sonarr badge only where a show match is certain.
- Settings page: connection status for each service (keys masked),
  sync interval, health thresholds, alert toggles — persisted in DB.
- Exit: from a lookup result, one tap reaches the right place in the
  right existing app; no request/download controls duplicated here.
- Commit: `feat(integrations): jellyseerr, radarr, sonarr status and deep links`.

### 3.8 Phase gate + docs

- `scripts/phase3-verify.sh`: DB integrity, counts vs Jellyfin Movies,
  sync idempotence, FTS lookup spot checks, poster cache hit, health
  collectors fresh, backup exists and restores to scratch.
- Fold renumbering + this plan into repo SWITCHOVER_PLAN.md and
  docs/PHASE3.md; update runbook (sync now, restore DB, read health
  cards, resolve ambiguity report).
- Exit gate: dashboard Library/Lookup answers match Jellyfin Movies;
  one DB is the only read source; health surface trusted; queue still
  paused or deliberately unpaused by Callan at home — not by this phase.

## Risks / open items to confirm in 3.0

- Jellyfin API key: exists or needs creating; Movies library ID/name.
- Jellyseerr/Radarr/Sonarr URLs, ports, API keys, and whether their
  APIs expose request/monitored state cleanly by TMDB ID.
- Path mapping between Jellyfin's view and app container/host paths.
- Sync interval and stale threshold defaults (propose 15 min / 1 h).
- Owned-disc list import scope: which lists are current enough to trust.
- Shows/music: explicitly later; schema ready, no truth claims yet.


## Step 3.0 findings (first inventory run, 2026-12-20 23:47 MST)

- Queue confirmed paused. All containers up: ripper-service healthy,
  makemkv / review / whipper-audio, jellyfin healthy (12.4.0, public
  info probe 200), seerr (container name `seerr`, not jellyseerr),
  radarr, sonarr.
- **Seerr/Radarr/Sonarr bind to 192.168.0.150 only** (5055/7878/8989),
  not localhost; first probes to 127.0.0.1 failed for that reason.
  Inventory defaults and .env.example corrected to the LAN IP.
  Jellyfin 8096 answers on localhost.
- Path mapping: Jellyfin/Radarr/Sonarr see `/mnt/jellyfin/Media` as
  `/media`; ripper sees `/mnt/jellyfin` unchanged. Canonical mapping:
  `/media/...` <-> `/mnt/jellyfin/Media/...`.
- DBs healthy (`quick_check: ok`): station.db 7.5 MB, WAL, 8,616 jobs;
  queue DB 201 MB (grew from 159 MB Dec 17), journal=delete, discs 724,
  rips 793, events 215,970, imported_artifacts 11,428;
  titles/media_items/files/review_items/jobs/transcode_jobs still 0.
- Library: Movies 943 entries / 942 folders, Shows 16, Music 144,
  Media-hevc 1 folder, Media-originals absent, pending_review and
  partial_recovery both empty. Disk 4.3 TB free of 13 TB.
- Blockers to close 3.0: JELLYFIN/JELLYSEERR/RADARR/SONARR API keys not
  yet in server ripper .env (TMDB/Discord are set); fresh DB backup;
  inventory re-run with keys to record Jellyfin Movies baseline count
  and Radarr/Sonarr/Seerr status.

- Keys collected 23:54 MST via scripts/phase3-collect-api-keys.sh:
  all four found in their own configs, written to ripper .env
  (backup .env.bak-phase3-20261220-235449), all verified HTTP 200.
  Note: Jellyfin has 5 keys (Seerr, Muse inventory, Muse, JellyTags,
  Homepage); script picked newest = Seerr's key. Create a dedicated
  'ripper' Jellyfin key and re-run collector so revoking Seerr's key
  cannot break the ripper.
- DB backup 23:54 MST: ~/ripper-backups/phase3-20261220-235453/
  (station.db + queue DB, sha256 recorded, quick_check ok, counts
  match live). SSH pipe target is callanmix@callanmix.duckdns.org;
  houseserver-ai alias key is ai-reader-only.

- Inventory re-run 23:56 MST: all env keys set, no blockers. Baseline:
  Jellyfin 12.4.0, Movies library id f137a2dd21bbc1b99aa5c0f6bf02a805
  at /media/Movies, movie TotalRecordCount=835 (vs 942 folders on
  disk; ~107-folder gap to explain in 3.3 reconciliation). Shows id
  a656b907eb3a73532e40e44b968d0225, Music id
  7e64e319657a9516ec78490da03edccb, Collections boxsets.
  Seerr 3.5.2, requests total=5. Radarr 7.0.3.10918: movies 5,
  monitored 5, hasFile 2, queue 0, health 5 entries (error+warning).
  Sonarr 4.0.20.3014: series 16 monitored, queue 0, health 3 entries.
  Radarr/Sonarr health entries are seed data for step 3.6.
  STEP 3.0 CLOSED.

## Step 3.1 built (2026-12-20 late evening)

- `canonical/` package: schema.py (migration v1), db.py
  (WAL/FK/busy-timeout connect, transactional append-only migrations,
  online backup with verification, integrity check), __main__.py CLI
  (init/status/backup/check). Default path $CANONICAL_DB_PATH else
  data/canonical.db (container: /data/canonical.db).
- Tables: sync_runs, titles (unique kind+tmdb_id, nulls allowed so
  same-title remakes never auto-merge), jellyfin_items (tombstone
  missing_since), files, discs, rips, review_items, transcode_jobs
  (station mirror), owned_discs, external_refs, health_checks (one
  open row per system+check, resolved kept as history), events
  (app events only, no log contents), titles_fts FTS5 + triggers.
- tests/unit/test_canonical_db.py: 8 tests green on Muse VM
  (fresh migrate, idempotent, pragmas, FK enforcement, FTS search,
  tombstone, tmdb uniqueness, health open-row, backup roundtrip).
- Awaiting: commit/push, server pull, `python3 -m canonical init`
  on server data/canonical.db, status/check output. Then step 3.2
  Jellyfin Movies sync.

- Server init 23:59 MST: commit 34a2746 pulled fast-forward, unit
  tests passed on server (chain continued), data/canonical.db
  created schema v1 WAL, all tables empty, CANONICAL_CHECK_OK.
  STEP 3.1 CLOSED.

## Steps 3.2-3.7 backend built (2026-12-20 late evening)

Built and fixture-tested (15 unit tests green) without touching live
data; every data command is dry-run-first and needs Callan's server
run to close its step:

- 3.2 `canonical/jellyfin.py`: Movies library discovery, paginated
  fetch, sync with tombstone/revive, duplicate-TMDB flagging,
  ambiguous same-title reporting (never auto-merge), poster cache
  (key stays server-side), sync_runs recording. Script:
  `scripts/phase3-jellyfin-sync.sh` (dry-run default, --apply runs
  twice to prove idempotence).
- 3.3 `canonical/backfill.py`: station.db -> files+transcode_jobs,
  queue DB discs/rips (events counted, NOT copied), review folders,
  owned-disc CSV import (conflicts reported), reconcile report
  including folders-on-disk vs Jellyfin gap sample. Script:
  `scripts/phase3-backfill.sh`.
- 3.4 partial: sync_runs + staleness in health; scheduled/container
  wiring and write-through bridges still need a deploy decision.
- 3.5 backend `canonical/queries.py`: library list/filters,
  FTS lookup with status badges, plain/CSV/TSV/JSON export. UI wiring
  into station/dashboard.py NOT done (Callan's uncommitted edits).
- 3.6/3.7 backend `canonical/integrations.py`: Seerr/Radarr/Sonarr
  read-only external_refs sync, health collectors (APIs, arr health
  entries, sync staleness, disk, queue pause, DB integrity/backup
  age), open/resolved health rows, Discord alert decision logic with
  cooldown (sending not wired).
- Schema migration v2: settings, drives registry shape,
  discs.legacy_disc_key (queue disc IDs are text).
- CLI: sync-jellyfin, backfill, reconcile, sync-integrations,
  health, lookup, export. Verify script: `scripts/phase3-verify.sh`.
- Open decisions for Callan: owned-disc list scope; sync interval
  (proposed 15 min / stale 60); dashboard UI wiring; container
  scheduling; dedicated Jellyfin 'ripper' API key.

- Dry-runs reviewed 2026-12-21 00:02 MST (commit 831e66a): Jellyfin
  fetched 835, would create 835 items / 833 titles, ambiguous 0,
  duplicate TMDB ids 11774 and 58790 (two items each, kept as
  versions). Backfill dry-run against still-empty canonical DB:
  station 8,616 jobs (6 done / 8,610 queued), queue 724 discs /
  793 rips / 215,970 source events, review 0; linking 0 because
  Jellyfin sync not yet applied -- apply order is sync first, then
  backfill, then verify.

- Apply reviewed 2026-12-21 00:03 MST: sync created 835/833;
  re-run zero creates/updates except updated_titles=4 (duplicate-TMDB
  versions flipping title fields -- fixed same night, repeat TMDB in
  a run no longer updates title fields). Backfill: files 8,616,
  linked 764 by exact feature path (extras unlinked -- fixed with
  parent-folder linking), discs 724, rips 793 linked 0 (no TMDB in
  rip metadata; diagnose script added), feature files not in
  Jellyfin 193, folders not in Jellyfin 193 of 942, Jellyfin items
  without file record 71, without TMDB 16. Integrations: Seerr
  5 requests/1 linked, Radarr 5/2, Sonarr 16. Health real cards:
  Radarr missing root folder /media/Movies + no indexers/download
  client; Sonarr no indexers/download client; APIs all ok; queue
  paused; 4,632 GB free. Lookup Crash=1996 correct; Shrek main
  feature absent from results (Collection/Halls only) -- diagnose.
  Canonical DB 29.6 MB, backup taken in verify.

- Link diagnosis 2026-12-21 00:05 MST: idempotence now zero-change.
  71 of 835 Jellyfin items are collection/boxset entries under
  /config/data/collections, not playable movies -- sync now filters
  to library locations (real movie count 764; those 71 tombstone on
  next sync). Math closes: 749 known folders + 15 multi-item-folder
  extras = 764; 193 unknown folders are real movie folders
  (mkv+Extras+backdrop) Jellyfin does not list -- needs a Jellyfin
  scan/identify decision from Callan; meanwhile backfill creates
  filesystem-sourced titles for feature files so lookup answers.
  Extras linking fixed via ancestor folders. Rip metadata has
  disc_label/run_dir/source_csv_rows (no TMDB); label-normalized
  title linking added. Shrek main feature is not in Jellyfin.

- Link round 2 reviewed 2026-12-21 00:07 MST: fetched 764,
  tombstoned 71 boxsets, idempotence zero. Files linked 6,737,
  file-only titles 183, titles 1,015, rips linked by label 302/793,
  Jellyfin items without file record 0, without TMDB 16. Lookup
  Cars/Shrek now answer from filesystem titles. Fixes built:
  features-first backfill so extras in unknown folders inherit
  file-only titles (1,879 unlinked), 'File on disk, not in
  Jellyfin' badge, collection pseudo-titles excluded from lookup.

- Dashboard UI built 2026-12-21 00:09 MST (Callan: finish dashboard,
  stop for the night): canonical/web.py Flask pages /library
  (stats, scope filters incl file-only/missing/duplicates, search,
  sort, grid/list, copy plain/csv/tsv/json with fallback textarea),
  /lookup (badges, not-found first class), /health (cards, refresh,
  service links), /poster/<id> proxy+cache (key server-side),
  /api/lookup + /api/library/export. Fixture-tested with Flask
  test client (all 200). scripts/phase3-wire-dashboard.py inserts
  registration into station/dashboard.py, nav into static index,
  ./data volume + env passthrough into compose (canonical DB at
  /app/data/canonical.db). Deploy: wire, commit, pull, compose
  up -d --build app, curl /library /lookup /health.

- Dashboard live Dec 21, 2026; menu/overview/transcode/ripper pages + local-first posters built same day. Jellyfin stale mount restart needed for its posters/playback.

## Phase 3 finish (2026-12-21 afternoon, Callan: finish all of Phase 3)

- Rip workers listed to start: root cause was threefold -- dashboard
  proxied worker control to 192.168.0.150:8000 (Portainer, not the
  in-container control API), the Ripper page only rendered workers
  with status files and sent no worker id on stop/restart, and the
  app container had no /dev/sr passthrough. Fixed: proxy stays on
  127.0.0.1:$WORKER_CONTROL_PORT, configured slots
  (RIP_WORKERS, default ripper-1:/dev/sr0 + ripper-2:/dev/sr1) are
  always listed with per-worker Start/Stop/Restart + drive-present
  badge, control API validates slot/device and errors plainly when a
  drive is absent, compose maps sr0 + ASUS-by-id sr1 + sg devices
  and the cdrom group into the app container.
- 3.4 scheduled sync: canonical/scheduler.py runs one cycle
  (Jellyfin sync -> backfill -> integrations -> health -> Discord
  alerts -> backup if due, keep 4) with per-step isolation; the
  entrypoint supervises it (ENABLE_CANONICAL_SYNC), interval from
  Settings (default 15 min). `sync-now [--scan]`, dashboard Sync-now
  button, Jellyfin scan trigger hook for rip-finalize/swap
  write-through. Transcode queue never touched.
- 3.6 Discord alerts: canonical/alerts.py sends opened/recovered/
  still-failing (cooldown default 6h, persisted), Settings toggle,
  `health --alert`, `test-alert [--send]`.
- 3.7 polish: Settings page (sync interval, stale threshold, alert
  toggle/cooldown, scan-before-sync, backup interval; connection
  status masked), lookup deep links to Jellyfin/Seerr/Radarr,
  Overview stale-sync banner.
- Owned discs: `import-owned --owned-csv|--owned-text` (plain
  "Title (Year)" HAVE-list format), idempotent, conflicts reported;
  owned-but-unlinked discs answer Lookup.
- Dedicated Jellyfin key: `jellyfin-key` /
  scripts/phase3-jellyfin-key.sh creates/adopts the 'ripper' key,
  verifies it, rewrites .env with backup, never prints values.
- Simplification cuts: review service removed from compose (:5005
  gone; stop/rm the old container once), old static page retired
  (/ redirects to /overview), pending-review badge/import retired.
- Git reconciliation: canonical registration + compose changes now
  live in the repo (station/dashboard.py, docker-compose.yml);
  scripts/phase3-reconcile-server.sh backs up the server diff,
  discards it, fast-forwards.
- 3.8 gate: scripts/phase3-verify.sh (unit tests, integrity, sync
  idempotence, reconcile incl. the 4 folders not in Jellyfin,
  health, lookup spot checks, worker slots, all pages 200, backup
  restore check). Tests: tests/unit/test_phase3_finish.py added;
  33 canonical tests green on the VM 2026-12-21.
- Still Callan/home-gated, not Phase 3 code: deploy + verify run on
  the server, Jellyfin container restart for the stale mount,
  identify the 4 folders Jellyfin does not list, import the current
  owned list, Phase 4 drive manager plug tests, transcode queue
  stays paused until home.

### Phase 3 closed (2026-12-21 15:58 MST)

Server evidence: workers ripper-1/ripper-2 listed stopped with drives
present and Start buttons; all dashboard pages 200, root redirects;
Discord alerts live (opened/still-failing/recovered); in-container
sync-now fetched 956 Jellyfin movies zero-change with backfill,
integrations, and health (17 cards) in the same cycle. Two live
fixes along the way: container localhost URL rewrite
(host.docker.internal) and a cross-process sync cycle lock.
Remaining items are home-gated or optional: Jellyfin container
restart for the stale mount, 4 unidentified folders, owned-list
import, dedicated Jellyfin key, Phase 4 drive manager.
