# Log rotation and database plan

Drafted 2026-12-20. Retention preference (Callan): roughly the last 10
items' worth of logs; the database is the long-term history.

## What exists today

- Per-disc run dirs already exist: `next/logs/<worker>/runs/<ts>_<label>/`
  with rip.log, run-events.ndjson, inspect.log, rip-once.stdout.log,
  result.json, plus one summary line per attempt in `runs.ndjson`.
- The unbounded growth is the flat `rip-cycle.log` per worker
  (624/666 MB on 2026-12-17, append-only, never rotated) and the
  accumulation of every run dir forever.
- Docker container logs have no rotation configured in compose.
- `db_recorder.py finish` stores the *contents* of every .log/.json/
  .ndjson/.csv/.txt/.tsv in the run dir into `imported_artifacts`,
  so rotating files on disk does not stop DB growth (159 MB, mostly
  events 125k rows + artifacts 11.4k rows as of 2026-12-17).

## Rotation plan (implement in Phase 3 with drive manager)

1. Run dirs: after `finish_run` records the result in the DB, prune to
   the newest 10 run dirs per worker. Exceptions: never prune a run
   tied to an unresolved pending_review / partial_recovery item, and
   keep the newest 10 *failed* runs separately if failures are being
   debugged (decide before implementing).
2. `rip-cycle.log`: it is a lifecycle log, not history. Rotate at
   worker start and at 10 MB, keep 3 compressed generations. Long-term
   record is runs.ndjson + DB events.
3. `runs.ndjson` and `rip-log.csv`: keep forever; one line per disc.
4. Docker logs: add to every compose service
   `logging: {driver: json-file, options: {max-size: 10m, max-file: 3}}`
   (Phase 2 compose change; takes effect on container recreate).
5. Stop ingesting full logs into the DB: `db_recorder finish` should
   store result.json, rip-summary.json, and the runs index, plus at
   most a capped tail (e.g. last 200 lines / 64 KB) of the failure log
   for failed runs. Then prune old `imported_artifacts` log content
   and VACUUM once, after a backup.
6. DB event noise: prune `worker_status`/idle events and
   `live_event_keys` older than 30 days; keep disc/rip/review events
   permanently. Same for station `temps` rows older than 30 days.
7. Dashboard Logs page (Phase 4) reads the retained run dirs; History
   reads the DB. That split is why 10 runs on disk is enough.

## Database: keep it, and what it is missing

Yes — the live queue DB is kept and is already mounted into the new
app container (`RIPPER_DB_DIR` -> /app/movie_ripper/system/database).
It is the canonical rip history. But as of 2026-12-17 it tracks less
than its schema suggests:

- Populated: discs (720), rips (789), events (125k), imported_runs,
  imported_artifacts, imported_csv_rows, workers/drives (2 each).
- Empty despite schema: titles, media_items, files, review_items,
  jobs, transcode_jobs (all 0 rows). So per-title classification,
  final library paths, checksums/sizes, and review state are NOT in
  the DB — review state lives in output folders.
- TMDB match, worker, error detail, sizes/durations exist only inside
  metadata_json blobs, not queryable columns. No TMDB id column.
- drives has no stable_id/vendor/model/serial/role (Phase 3 registry
  adds these; srN must stop being identity).
- Audio CD tracks/album/MusicBrainz id are not structured.
- Review decisions (who/when/what was chosen) are not recorded.
- Transcode lives in a separate station.db with no link back to the
  rip/media item that produced the file (path only). Phase 7 should
  either merge station jobs into transcode_jobs or add rip_id /
  media_item_id to station jobs.
- No schema version/migrations table; queue DB is not in WAL mode
  (station.db is). Add both before more writers (dashboard, drive
  manager) start writing concurrently.

Fix order: Phase 3 drive registry + WAL + migrations; Phase 5 parity
writes titles/media_items/files/review_items for real; Phase 6 review
decisions recorded; Phase 7 transcode linked to rip/media item.
