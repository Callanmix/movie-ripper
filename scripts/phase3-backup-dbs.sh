#!/usr/bin/env bash
# Phase 3 step 3.0: online-backup station.db + queue DB, checksum, and
# verify the copies (quick_check + table counts). Never overwrites an
# existing backup dir. Source DBs are opened read-only via SQLite backup.
# Usage: bash phase3-backup-dbs.sh | tee phase3-backup.txt
set -euo pipefail
python3 - <<'PY'
import hashlib, os, sqlite3, sys
from datetime import datetime
from pathlib import Path

HOME = Path.home()
stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
dest = Path(os.environ.get(
    "BACKUP_DIR", HOME / f"ripper-backups/phase3-{stamp}"))
if dest.exists():
    sys.exit(f"refusing to overwrite existing {dest}")
dest.mkdir(parents=True)

sources = [
    HOME / "services/ripper/data/station/station.db",
    HOME / "services/movie-ripper/v2/system/database/media-ripper-queue.db",
]
for src in sources:
    if not src.exists():
        print(f"MISSING {src}")
        continue
    out = dest / src.name
    print(f"backing up {src} -> {out}")
    src_con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dst_con = sqlite3.connect(out)
    with dst_con:
        src_con.backup(dst_con)
    dst_con.close(); src_con.close()
    h = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"  sha256 {h}  bytes {out.stat().st_size}")
    con = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    print("  quick_check:", con.execute("PRAGMA quick_check").fetchone()[0])
    for (t,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        print(f"  {t}: {n}")
    con.close()
print(f"BACKUP_OK {dest}")
PY
