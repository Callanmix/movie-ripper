"""CLI for the canonical DB.

    python -m canonical init|status|backup|check [--db PATH]
    python -m canonical sync-jellyfin [--dry-run] [--db PATH]
    python -m canonical backfill [--dry-run] [--owned-csv PATH --owned-source NAME]
    python -m canonical reconcile [--movies-dir PATH]
    python -m canonical sync-integrations
    python -m canonical health
    python -m canonical lookup "title text"
    python -m canonical export [--format plain|csv|tsv|json]

Secrets come from the server .env (see canonical/env.py); values are
never printed. Data-changing commands are dry-run where the plan
requires a report before writes.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .db import (
    backup_db,
    connect,
    current_version,
    default_db_path,
    integrity_check,
    migrate,
    open_canonical,
    table_counts,
)
from .schema import LATEST_VERSION

STATION_DB = "data/station/station.db"
QUEUE_DB = "../movie-ripper/v2/system/database/media-ripper-queue.db"
REVIEW_ROOTS = [
    "../movie-ripper/v2/output/pending_review",
    "../movie-ripper/v2/output/partial_recovery",
]
MOVIES_DIR = "/mnt/jellyfin/Media/Movies"


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="canonical")
    parser.add_argument(
        "command",
        choices=["init", "status", "backup", "check", "sync-jellyfin",
                 "backfill", "reconcile", "sync-integrations", "health",
                 "lookup", "export"],
    )
    parser.add_argument("text", nargs="?", default=None,
                        help="lookup text")
    parser.add_argument("--db", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--station-db", default=STATION_DB)
    parser.add_argument("--queue-db", default=QUEUE_DB)
    parser.add_argument("--movies-dir", default=MOVIES_DIR)
    parser.add_argument("--owned-csv", default=None)
    parser.add_argument("--owned-source", default="owned-list")
    parser.add_argument("--owned-state", default="unknown")
    parser.add_argument("--format", default="plain",
                        choices=["plain", "csv", "tsv", "json"])
    args = parser.parse_intermixed_args(argv)
    db_path = Path(args.db) if args.db else default_db_path()

    if args.command in ("status", "check", "backup") and not db_path.exists():
        print(f"canonical DB does not exist yet: {db_path} (run init first)")
        return 1

    if args.command in ("init", "status", "backup", "check"):
        con = connect(db_path)
        try:
            if args.command == "init":
                applied = migrate(con)
                print(f"db: {db_path}")
                print(f"schema_version: {current_version(con)}"
                      f" (latest {LATEST_VERSION})")
                print("migrations_applied: "
                      f"{applied or 'none (already up to date)'}")
                print(f"integrity_check: {integrity_check(con)}")
                print("CANONICAL_INIT_OK")
                return 0
            if args.command == "status":
                print(f"db: {db_path} ({db_path.stat().st_size} bytes)")
                print(f"schema_version: {current_version(con)}"
                      f" (latest {LATEST_VERSION})")
                print("journal_mode: "
                      f"{con.execute('PRAGMA journal_mode').fetchone()[0]}")
                for table, count in table_counts(con).items():
                    print(f"  {table}: {count}")
                return 0
            if args.command == "check":
                result = integrity_check(con)
                fk = con.execute("PRAGMA foreign_key_check").fetchall()
                print(f"integrity_check: {result}")
                print(f"foreign_key_violations: {len(fk)}")
                ok = result == "ok" and not fk
                print("CANONICAL_CHECK_OK" if ok else "CANONICAL_CHECK_FAILED")
                return 0 if ok else 1
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            out = Path(args.out) if args.out else (
                db_path.parent / f"canonical-backup-{stamp}.db")
            report = backup_db(con, out)
            _print_json(report)
            ok = report["integrity_check"] == "ok"
            print("CANONICAL_BACKUP_OK" if ok else "CANONICAL_BACKUP_FAILED")
            return 0 if ok else 1
        finally:
            con.close()

    con = open_canonical(db_path)
    try:
        if args.command == "sync-jellyfin":
            from .env import load_env_file, require
            from .jellyfin import JellyfinClient, sync_movies

            env = load_env_file()
            require(env, "JELLYFIN_URL", "JELLYFIN_API_KEY")
            client = JellyfinClient(env["JELLYFIN_URL"],
                                    env["JELLYFIN_API_KEY"])
            library = client.movies_library()
            items = client.fetch_movies(library["id"])
            print(f"library: {library['name']} id={library['id']}"
                  f" locations={library['locations']}")
            counts = sync_movies(con, items, library,
                                 dry_run=args.dry_run)
            _print_json(counts)
            print("JELLYFIN_SYNC_DRY_RUN" if args.dry_run
                  else "JELLYFIN_SYNC_OK")
            return 0

        if args.command == "backfill":
            from . import backfill as bf

            def run_all():
                report = {}
                if Path(args.station_db).exists():
                    report["station"] = bf.backfill_station(
                        con, args.station_db)
                else:
                    report["station"] = f"missing: {args.station_db}"
                if Path(args.queue_db).exists():
                    report["queue"] = bf.backfill_queue(con, args.queue_db)
                else:
                    report["queue"] = f"missing: {args.queue_db}"
                report["review"] = bf.backfill_review_folders(
                    con, REVIEW_ROOTS)
                if args.owned_csv:
                    report["owned"] = bf.backfill_owned_csv(
                        con, args.owned_csv, args.owned_source,
                        args.owned_state)
                report["merge"] = bf.merge_duplicate_titles(con)
                report["reconcile"] = bf.reconcile_report(
                    con, args.movies_dir)
                return report

            if args.dry_run:
                con.execute("SAVEPOINT backfill_dry")
                try:
                    report = run_all()
                finally:
                    con.execute("ROLLBACK TO backfill_dry")
                    con.execute("RELEASE backfill_dry")
            else:
                with con:
                    report = run_all()
            _print_json(report)
            print("BACKFILL_DRY_RUN" if args.dry_run else "BACKFILL_OK")
            return 0

        if args.command == "reconcile":
            from .backfill import reconcile_report

            _print_json(reconcile_report(con, args.movies_dir))
            print("RECONCILE_OK")
            return 0

        if args.command == "sync-integrations":
            from . import integrations as integ
            from .env import load_env_file

            env = load_env_file()
            report = {}
            if env.get("RADARR_URL") and env.get("RADARR_API_KEY"):
                with con:
                    report["radarr"] = integ.sync_radarr(
                        con, env["RADARR_URL"], env["RADARR_API_KEY"])
            if env.get("SONARR_URL") and env.get("SONARR_API_KEY"):
                with con:
                    report["sonarr"] = integ.sync_sonarr(
                        con, env["SONARR_URL"], env["SONARR_API_KEY"])
            if env.get("JELLYSEERR_URL") and env.get("JELLYSEERR_API_KEY"):
                with con:
                    report["jellyseerr"] = integ.sync_seerr(
                        con, env["JELLYSEERR_URL"],
                        env["JELLYSEERR_API_KEY"])
            _print_json(report)
            print("INTEGRATIONS_SYNC_OK")
            return 0

        if args.command == "health":
            from .env import load_env_file
            from .integrations import collect_health

            cards = collect_health(con, load_env_file(), db_path,
                                   movies_dir=args.movies_dir)
            for card in cards:
                print(f"[{card['status']}] {card['system']}/"
                      f"{card['check']}: {card['summary']}"
                      f" ({card['transition']})")
            print("HEALTH_OK")
            return 0

        if args.command == "lookup":
            from .queries import lookup

            if not args.text:
                print('usage: python -m canonical lookup "title"')
                return 2
            _print_json(lookup(con, args.text))
            return 0

        if args.command == "export":
            from .queries import export_list, library

            rows = library(con, limit=100000)
            sys.stdout.write(export_list(rows, args.format))
            print(f"# {len(rows)} titles", file=sys.stderr)
            return 0
    finally:
        con.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
