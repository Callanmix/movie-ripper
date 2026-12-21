"""Step 3.4: keep the canonical DB current.

One cycle = Jellyfin Movies sync -> backfill (station/queue) ->
integrations sync -> health collect -> Discord alerts -> backup if
due. Each step is isolated: a dead Jellyfin keeps the last good
snapshot and the failure lands in the report + health, never as
wrong data. The loop runs as a supervised process in the app
container (entrypoint.sh); `python -m canonical sync-now` runs one
cycle by hand, and the dashboard Sync-now button calls the same code.

The transcode queue is never touched here: pausing/unpausing stays
Callan's call.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .db import backup_db, default_db_path, open_canonical
from .env import load_env_file, reachable_url
from .settings import get_bool, get_int

_CYCLE_LOCK = threading.Lock()


@contextlib.contextmanager
def _cycle_file_lock(db_path, wait_seconds: float = 0):
    """Cross-process cycle lock (scheduler vs sync-now CLI).

    The threading lock only covers one process; the scheduler and a
    hand-run sync-now are different processes and collided on the
    SQLite write lock. Yields True when acquired.
    """
    lock_path = Path(db_path).with_suffix(".sync.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")
    deadline = time.monotonic() + wait_seconds
    acquired = False
    try:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.5)
        yield acquired
    finally:
        if acquired:
            fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def _paths(env: dict) -> dict:
    in_container = Path("/app/canonical").is_dir()
    return {
        "station_db": env.get(
            "STATION_DB_PATH",
            "/data/station.db" if in_container
            else "data/station/station.db"),
        "queue_db": env.get(
            "QUEUE_DB_PATH",
            "/app/movie_ripper/system/database/media-ripper-queue.db"
            if in_container else
            "../movie-ripper/v2/system/database/media-ripper-queue.db"),
        "movies_dir": env.get("MOVIES_DIR", "/mnt/jellyfin/Media/Movies"),
        "pause_file": env.get(
            "TRANSCODE_PAUSE_FILE",
            "/data/PAUSE" if in_container else "data/station/PAUSE"),
    }


def _step(report: dict, name: str, fn) -> None:
    try:
        report[name] = fn()
    except Exception as exc:  # one dead service must not stop the rest
        report[name] = {"error": f"{type(exc).__name__}: {exc}"}


def run_sync_cycle(con, env: dict | None = None, db_path=None,
                   trigger_scan: bool = False,
                   jellyfin_client=None,
                   lock_wait: float = 0) -> dict:
    """Run one full cycle. Returns a JSON-able report.

    Overlapping cycles are refused (scheduler/dashboard) or waited
    out (sync-now CLI passes lock_wait), never run concurrently.
    """
    if not _CYCLE_LOCK.acquire(blocking=False):
        return {"skipped": "a sync cycle is already running"}
    try:
        db_path = Path(db_path) if db_path else default_db_path()
        with _cycle_file_lock(db_path, lock_wait) as acquired:
            if not acquired:
                return {"skipped":
                        "a sync cycle is already running (other process)"}
            return _run_cycle_locked(con, env, db_path, trigger_scan,
                                     jellyfin_client)
    finally:
        _CYCLE_LOCK.release()


def _run_cycle_locked(con, env, db_path, trigger_scan,
                      jellyfin_client) -> dict:
    env = load_env_file() if env is None else env
    paths = _paths(env)
    report: dict = {"started_at": datetime.now(timezone.utc).isoformat(
        timespec="seconds")}

    def jellyfin_step():
        if not (env.get("JELLYFIN_URL") and env.get("JELLYFIN_API_KEY")):
            return {"skipped": "JELLYFIN_URL/JELLYFIN_API_KEY not set"}
        from .jellyfin import JellyfinClient, sync_movies
        client = jellyfin_client or JellyfinClient(
            reachable_url(env["JELLYFIN_URL"]),
            env["JELLYFIN_API_KEY"])
        if trigger_scan or get_bool(con, "scan_before_sync"):
            client.trigger_library_scan()
            report["jellyfin_scan"] = "triggered"
        library = client.movies_library()
        items = client.fetch_movies(library["id"])
        return sync_movies(con, items, library)

    _step(report, "jellyfin", jellyfin_step)

    def backfill_step():
        from . import backfill as bf
        out = {}
        if Path(paths["station_db"]).exists():
            out["station"] = bf.backfill_station(
                con, paths["station_db"])
        else:
            out["station"] = f"missing: {paths['station_db']}"
        if Path(paths["queue_db"]).exists():
            out["queue"] = bf.backfill_queue(con, paths["queue_db"])
        else:
            out["queue"] = f"missing: {paths['queue_db']}"
        out["merge"] = bf.merge_duplicate_titles(con)
        con.commit()
        return out

    _step(report, "backfill", backfill_step)

    def integrations_step():
        from . import integrations as integ
        out = {}
        if env.get("RADARR_URL") and env.get("RADARR_API_KEY"):
            out["radarr"] = integ.sync_radarr(
                con, env["RADARR_URL"], env["RADARR_API_KEY"])
        if env.get("SONARR_URL") and env.get("SONARR_API_KEY"):
            out["sonarr"] = integ.sync_sonarr(
                con, env["SONARR_URL"], env["SONARR_API_KEY"])
        if env.get("JELLYSEERR_URL") and env.get("JELLYSEERR_API_KEY"):
            out["jellyseerr"] = integ.sync_seerr(
                con, env["JELLYSEERR_URL"], env["JELLYSEERR_API_KEY"])
        con.commit()
        return out or {"skipped": "no integration keys set"}

    _step(report, "integrations", integrations_step)

    def health_step():
        from .alerts import dispatch_alerts
        from .integrations import collect_health
        cards = collect_health(
            con, env, db_path, movies_dir=paths["movies_dir"],
            pause_file=paths["pause_file"],
            stale_after_minutes=get_int(con, "stale_after_minutes"))
        return {"cards": len(cards),
                "open": sum(1 for c in cards if c["status"] != "ok"),
                "alerts": dispatch_alerts(con, cards, env)}

    _step(report, "health", health_step)

    def backup_step():
        interval_days = get_int(con, "backup_interval_days")
        backups = sorted(db_path.parent.glob("canonical-backup-*.db"))
        if backups:
            age_days = (time.time() - backups[-1].stat().st_mtime) / 86400
            if age_days < interval_days:
                return {"skipped": f"last backup {age_days:.1f}d ago"}
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        result = backup_db(
            con, db_path.parent / f"canonical-backup-{stamp}.db")
        # Keep the newest 4 backups.
        backups = sorted(db_path.parent.glob("canonical-backup-*.db"))
        for old in backups[:-4]:
            old.unlink(missing_ok=True)
        return {"path": result["path"], "bytes": result["bytes"],
                "integrity_check": result["integrity_check"]}

    def drives_step():
        from .drives import export_registry, sync_registry
        drives = sync_registry(con)
        export_registry(con, db_path)
        return {"present": sum(1 for d in drives
                                if d["status"] == "present"),
                "mapped": sum(1 for d in drives if d["mapped_worker"])}

    _step(report, "drives", drives_step)
    _step(report, "backup", backup_step)
    report["finished_at"] = datetime.now(timezone.utc).isoformat(
        timespec="seconds")
    return report


def scheduler_loop(max_cycles: int | None = None, sleep=time.sleep,
                   cycle_fn=None) -> int:
    """Supervised loop: cycle, sleep the configured interval, repeat.

    Interval is re-read each round so the Settings page takes effect
    without a restart. A failed cycle never exits the loop.
    """
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        con = open_canonical()
        try:
            interval_minutes = get_int(con, "sync_interval_minutes")
            if cycle_fn is not None:
                report = cycle_fn(con)
            else:
                report = run_sync_cycle(con)
            errors = [k for k, v in report.items()
                      if isinstance(v, dict) and "error" in v]
            print(f"[canonical-sync] cycle done"
                  f" errors={errors or 'none'}"
                  f" next in {interval_minutes} min", flush=True)
        except Exception as exc:
            interval_minutes = 15
            print(f"[canonical-sync] cycle failed: "
                  f"{type(exc).__name__}: {exc}", flush=True)
        finally:
            con.close()
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        sleep(interval_minutes * 60)
    return cycles
