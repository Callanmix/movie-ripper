#!/usr/bin/env bash
# Failed-disc guard (no auto-retry loop) + audio CD stall watchdog.
# Recreates ONLY ripper-service (app). Workers are children of that
# container, so this refuses while a rip/inspect is active unless
# FORCE=1 (which kills those rips). makemkv/whipper-audio untouched.
set -euo pipefail
cd "$HOME/services/ripper"
git pull --ff-only
git rev-parse --short HEAD

grep -q 'failed-disc-token' movie_ripper/runtime/rip-cycle.sh || {
  echo "MARKER MISSING: failed-disc-token in rip-cycle.sh"; exit 1; }
grep -q 'audio_stall' movie_ripper/runtime/rip-audio-cd.sh || {
  echo "MARKER MISSING: audio_stall in rip-audio-cd.sh"; exit 1; }
grep -q 'failed-disc-token' app/control-service.py || {
  echo "MARKER MISSING: failed-disc-token in control-service.py"
  exit 1; }
bash -n movie_ripper/runtime/rip-cycle.sh
bash -n movie_ripper/runtime/rip-audio-cd.sh
python3 -m py_compile app/control-service.py
echo "markers + syntax ok"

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

docker compose build app
docker compose up -d app

code=000
for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
    http://127.0.0.1:8088/ripper || echo 000)
  [ "$code" = "200" ] && break
  sleep 2
done
echo "ripper_page=$code"
[ "$code" = "200" ] || { docker logs ripper-service --tail 30; exit 1; }

# Verify the NEW code is inside the running container, not just
# in the repo (built is not deployed).
docker exec ripper-service grep -q 'failed-disc-token' \
  /app/movie_ripper/runtime/rip-cycle.sh || {
  echo "MARKER MISSING in container: rip-cycle.sh"; exit 1; }
docker exec ripper-service grep -q 'audio_stall' \
  /app/movie_ripper/runtime/rip-audio-cd.sh || {
  echo "MARKER MISSING in container: rip-audio-cd.sh"; exit 1; }
echo "container markers ok"

curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("device"), w.get("phase"), w.get("detail")) for w in d["workers"]]'
echo "NOTE: workers do not auto-start; start ONE from the Ripper page."
echo "NO_LOOP_STALL_OK"
