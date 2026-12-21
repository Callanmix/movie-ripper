"""CLI for the canonical DB: init, status, backup, check.

    python -m canonical init   [--db PATH]
    python -m canonical status [--db PATH]
    python -m canonical backup [--db PATH] [--out PATH]
    python -m canonical check  [--db PATH]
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
    table_counts,
)
from .schema import LATEST_VERSION


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="canonical")
    parser.add_argument("command", choices=["init", "status", "backup", "check"])
    parser.add_argument("--db", default=None, help="DB path (default $CANONICAL_DB_PATH or data/canonical.db)")
    parser.add_argument("--out", default=None, help="backup destination path")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else default_db_path()

    if args.command in ("status", "check", "backup") and not db_path.exists():
        print(f"canonical DB does not exist yet: {db_path} (run init first)")
        return 1

    con = connect(db_path)
    try:
        if args.command == "init":
            applied = migrate(con)
            print(f"db: {db_path}")
            print(f"schema_version: {current_version(con)} (latest {LATEST_VERSION})")
            print(f"migrations_applied: {applied or 'none (already up to date)'}")
            print(f"integrity_check: {integrity_check(con)}")
            print("CANONICAL_INIT_OK")
            return 0

        if args.command == "status":
            print(f"db: {db_path} ({db_path.stat().st_size} bytes)")
            print(f"schema_version: {current_version(con)} (latest {LATEST_VERSION})")
            print(f"journal_mode: {con.execute('PRAGMA journal_mode').fetchone()[0]}")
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

        if args.command == "backup":
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            out = Path(args.out) if args.out else (
                db_path.parent / f"canonical-backup-{stamp}.db"
            )
            report = backup_db(con, out)
            print(json.dumps(report, indent=2, sort_keys=True))
            ok = report["integrity_check"] == "ok"
            print("CANONICAL_BACKUP_OK" if ok else "CANONICAL_BACKUP_FAILED")
            return 0 if ok else 1
    finally:
        con.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
