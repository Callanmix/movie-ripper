#!/usr/bin/env bash
# Ripper page rows + per-worker progress bars.
# Recreates ONLY ripper-service. Workers are children of that
# container, so this refuses while a rip/inspect is active
# unless FORCE=1 (which kills those rips).
set -euo pipefail
cd "$HOME/services/ripper"

grep -q 'cards rows' canonical/web.py || {
  echo "MARKER MISSING: cards rows in canonical/web.py"; exit 1; }
grep -q 'progress_percent' canonical/web.py || {
  echo "MARKER MISSING: progress_percent in canonical/web.py"; exit 1; }
grep -q 'parse_run_progress' app/control-service.py || {
  echo "MARKER MISSING: parse_run_progress in app/control-service.py"
  exit 1; }
echo "markers ok"

active=$(curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(",".join(w["worker"]+":"+str(w.get("phase")) for w in d["workers"] if w.get("phase") in ("ripping","inspecting","copying")))' \
  2>/dev/null || echo "unknown")
if [ -n "$active" ] && [ "$active" != "unknown" ] \
   && [ "${FORCE:-0}" != "1" ]; then
  echo "REFUSING: active rips ($active). Recreating ripper-service"
  echo "kills its worker children. Wait, stop them, or FORCE=1."
  exit 1
fi
echo "active=${active:-none} force=${FORCE:-0}"

git pull --ff-only
grep -q 'cards rows' canonical/web.py || {
  echo "MARKER MISSING after pull"; exit 1; }

docker compose build app
docker compose up -d app

for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
    http://127.0.0.1:8088/ripper || echo 000)
  [ "$code" = "200" ] && break
  sleep 2
done
echo "ripper_page=$code"
[ "$code" = "200" ] || { docker logs ripper-service --tail 30; exit 1; }

curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("phase"), w.get("progress_percent"), w.get("progress_label")) for w in d["workers"]]'
echo "NOTE: workers do not auto-start; start them from the Ripper page."
echo "RIPPER_ROWS_PROGRESS_OK"
