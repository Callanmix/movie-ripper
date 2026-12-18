# Phase 2 compose foundation — deployment checklist

Status: files prepared 2026-12-17; not yet deployed. v2 is still the runner.

## What changed
- `docker-compose.yml`: four services (app, makemkv, whipper-audio,
  review). The last three sit behind the `full` profile so a plain
  `docker compose up` cannot collide with the running v2 containers.
- Review app gets a built image (`movie_ripper/review-app/Dockerfile`),
  no pip install on start. The broken `./v2/next` mount is gone.
- App image copies the whole `movie_ripper/` tree; `.dockerignore`
  keeps output, DBs, and staging out of the build.
- Entrypoint supervises control API + transcode worker + dashboard;
  if one exits, the container exits and compose restarts it whole.
- Dashboard binds 0.0.0.0 in `config.toml`.
- sg defaults updated to sg2/sg4 (observed 2026-12-17); Phase 3
  registry replaces hardcoded sg mappings.

## Before deploying the full profile on the server
1. Create `~/services/ripper/.env` on the server (does not exist yet):
   copy TMDB/Discord values from the v2 env; set paths only if the
   compose defaults are wrong.
2. Confirm output canonicalization: makemkv writes
   `movie-ripper/output`, review/rip output is `movie-ripper/v2/output`.
   Phase 2 keeps both as-is via env vars; merging them is a deliberate
   later step, not a side effect.
3. Stop the v2 compose services that own the container names
   (makemkv, whipper-audio, movie-ripper-review-app) at a disc boundary.
4. `docker compose --profile full up -d --build`, then verify:
   dashboard :8088, control :8010/health, review :5005, makemkv and
   whipper containers up, a file created by each container is writable
   by the others, VAAPI visible (`vainfo` in app container).
5. Rollback: `docker compose --profile full down`, restart v2 compose.
