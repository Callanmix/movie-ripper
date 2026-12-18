#!/usr/bin/env bash
# Phase 0 backup: queue DB (via SQLite online backup) + MakeMKV config.
# Run on houseserver as callanmix BEFORE any switch-over change.
# Usage: bash phase0-backup.sh [backup-root]
# Default backup root: ~/ripper-backups/<timestamp>/
set -euo pipefail

V2_ROOT="${V2_ROOT:-/home/callanmix/services/movie-ripper}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DEST="${1:-$HOME/ripper-backups/$STAMP}"

if [ -e "$DEST" ]; then
  echo "Refusing to overwrite existing $DEST" >&2
  exit 1
fi
OWNER="$(stat -c %U "$V2_ROOT" 2>/dev/null || echo unknown)"
if [ "$(id -un)" != "$OWNER" ]; then
  echo "Run this as $OWNER (you are $(id -un)): the backup may contain the MakeMKV key." >&2
  echo "Example: ssh $OWNER@192.168.0.150" >&2
  exit 1
fi
mkdir -p "$DEST"

echo "Backing up to $DEST"

# Queue DBs: online backup so a running writer cannot tear the copy.
python3 - "$V2_ROOT" "$DEST" <<'PY'
import glob, os, sqlite3, sys
root, dest = sys.argv[1], sys.argv[2]
dbs = sorted(glob.glob(os.path.join(root, "**", "*.db"), recursive=True))
if not dbs:
    print("WARNING: no .db files found under", root)
for src in dbs:
    name = os.path.relpath(src, root).replace(os.sep, "__")
    dst = os.path.join(dest, name)
    print(f"DB backup: {src} -> {dst}")
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    out = sqlite3.connect(dst)
    con.backup(out)
    out.close(); con.close()
    # Verify the copy opens and count tables.
    check = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
    n = check.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    print(f"  verified: {n} tables, {os.path.getsize(dst)} bytes")
    check.close()
PY

# MakeMKV config (contains key/settings/hooks: treat backup as private).
for cfg in "$V2_ROOT/config" "$V2_ROOT/v2/config" "/home/callanmix/services/ripper/config"; do
  if [ -d "$cfg" ]; then
    name="makemkv-config-$(echo "$cfg" | tr '/' '_').tar.gz"
    echo "Config archive: $cfg -> $DEST/$name"
    tar -czf "$DEST/$name" -C "$(dirname "$cfg")" "$(basename "$cfg")"
  fi
done

# Checksums for everything backed up.
(cd "$DEST" && find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 -r sha256sum > SHA256SUMS && cat SHA256SUMS)
chmod -R go-rwx "$DEST"
echo "Done. Keep $DEST private: it may contain the MakeMKV key."
