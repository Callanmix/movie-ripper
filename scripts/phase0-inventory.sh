#!/usr/bin/env bash
# Phase 0 read-only inventory for the ripper switch-over.
# Run on houseserver. Prints key NAMES only, never secret values.
# Usage: bash phase0-inventory.sh | tee phase0-inventory.txt
set -u

V2_ROOT="${V2_ROOT:-/home/callanmix/services/movie-ripper}"
echo "== date / host =="
date -Is; hostname; id

echo
echo "== v2 tree (files, sizes) =="
find "$V2_ROOT" -type f \
  -not -path '*/output/*' -not -path '*/next/logs/*' \
  -not -name '*.db*' -not -name '.env' -not -path '*/__pycache__/*' \
  -printf '%s\t%p\n' 2>/dev/null | sort -k2

echo
echo "== v2 file hashes (sha256) =="
find "$V2_ROOT" -type f \
  -not -path '*/output/*' -not -path '*/next/logs/*' \
  -not -name '*.db*' -not -name '.env' -not -path '*/__pycache__/*' \
  -print0 2>/dev/null | sort -z | xargs -0 -r sha256sum 2>/dev/null

echo
echo "== env key names only =="
for f in "$V2_ROOT/.env" "$V2_ROOT/v2/.env" "/home/callanmix/services/ripper/.env"; do
  if [ -r "$f" ]; then
    echo "-- $f"
    grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$f" | cut -d= -f1 | sort
  else
    echo "-- $f (not readable)"
  fi
done

echo
echo "== docker =="
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>&1 \
  || echo "docker not accessible as this user"

echo
echo "== listening ports =="
ss -tlnp 2>/dev/null || ss -tln

echo
echo "== optical drives =="
lsusb 2>/dev/null || true
ls -l /dev/sr* /dev/sg* 2>/dev/null || true
ls -l /dev/disk/by-id/ 2>/dev/null | grep -iE 'sr|cd|dvd|bd|optical' || true
cat /proc/sys/dev/cdrom/info 2>/dev/null || true

echo
echo "== queue DB table counts =="
python3 - "$V2_ROOT" <<'PY'
import glob, os, sqlite3, sys
root = sys.argv[1]
for path in sorted(glob.glob(os.path.join(root, "**", "*.db"), recursive=True)):
    print(f"-- {path} ({os.path.getsize(path)} bytes)")
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for t in tables:
            n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            print(f"   {t}: {n}")
        con.close()
    except Exception as e:
        print(f"   error: {e}")
PY

echo
echo "== disk space =="
df -h "$V2_ROOT" /mnt/jellyfin 2>/dev/null || df -h

echo
echo "== done =="
