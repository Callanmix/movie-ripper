#!/usr/bin/env bash
# Step 3.8: Phase 3 verification gate.
# Unit tests, DB integrity, sync idempotence, reconcile (incl.
# folders not in Jellyfin), health, lookup spot checks, worker
# slots, dashboard pages, backup restore check.
# Sync/backfill are idempotent upserts; backup writes a new file.
# Transcode queue is never touched.
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"

echo "== unit tests =="
python3 -m unittest discover -s tests/unit 2>&1 | tail -3

echo "== canonical DB =="
python3 -m canonical check
python3 -m canonical status

echo "== Jellyfin sync idempotence (second run must be zero-change) =="
python3 -m canonical sync-jellyfin
python3 -m canonical sync-jellyfin

echo "== reconcile =="
python3 -m canonical reconcile

echo "== integrations + health =="
python3 -m canonical sync-integrations
python3 -m canonical health

echo "== lookup spot checks =="
python3 -m canonical lookup "Crash" | head -30
python3 -m canonical lookup "Cars" | head -30

echo "== rip worker slots (must list configured workers) =="
curl -fsS http://127.0.0.1:8010/api/workers/status || \
  curl -fsS http://127.0.0.1:8088/api/ripping/status
echo

echo "== dashboard pages =="
for p in overview library lookup transcode ripper health settings; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:8088/$p")
  echo "$p $code"
  [[ "$code" == "200" ]] || { echo "FAIL: /$p returned $code"; exit 1; }
done
root_code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8088/)
echo "root $root_code (redirect to /overview expected)"

echo "== backup + restore check =="
python3 -m canonical backup
latest=$(ls -t data/canonical-backup-*.db | head -1)
python3 - "$latest" <<'PY'
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print("backup integrity:", con.execute("PRAGMA integrity_check").fetchone()[0])
print("backup titles:", con.execute("SELECT COUNT(*) FROM titles").fetchone()[0])
PY

echo "PHASE3_VERIFY_OK"
