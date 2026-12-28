#!/usr/bin/env bash
# Queue-DB env fix deploy: rebuild app, restart the 3 workers,
# verify status writes stop failing. CRLF-safe pipe from laptop:
#   Get-Content scripts\worker-env-fix-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -euo pipefail
cd ~/services/ripper
git pull --ff-only
git log --oneline -2
docker compose --profile full build app
docker compose --profile full up -d app
for i in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8088/ripper -o /dev/null 2>/dev/null && break
  sleep 2
  [ "$i" = "30" ] && { docker logs ripper-service --tail 40; exit 3; }
done
# App recreate killed the watchers; start them fresh.
for w in ripper-1 ripper-2 ripper-3; do
  curl -s -X POST http://127.0.0.1:8088/api/ripping/start \
    -H "Content-Type: application/json" -d "{\"worker\":\"$w\"}"
  echo
done
sleep 8
curl -s http://127.0.0.1:8088/api/ripping/status -o /tmp/worker-status.json
python3 - <<'PY'
import json
data = json.load(open("/tmp/worker-status.json"))
for w in data["workers"]:
    print(w["worker"], w["device"], w["status"], "pid", w.get("pid"))
assert data["running"] == data["count"] == 3
PY
for w in ripper-1 ripper-2 ripper-3; do
  echo "-- $w"
  tail -n 3 "system/workers/$w/rip-cycle.log"
done
echo "WORKER_ENV_FIX_OK"
