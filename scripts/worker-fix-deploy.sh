#!/usr/bin/env bash
# Rip-worker fix deploy + verify (Dec 28, 2026).
# Run via the CRLF-safe pipe from the laptop repo:
#   Get-Content scripts\worker-fix-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
# Recreates app + makemkv + whipper-audio, then starts all three
# rip workers. A disc in any drive will start ripping -- that is
# the test. Refuses while a transcode is encoding (FORCE=1 skips).
set -euo pipefail
cd ~/services/ripper

echo "== git pull =="
git pull --ff-only
git log --oneline -3

echo "== transcode check =="
if curl -fsS http://127.0.0.1:8088/api/status -o /tmp/ripper-status.json 2>/dev/null; then
  if python3 -c "import json,sys; sys.exit(0 if json.load(open('/tmp/ripper-status.json')).get('current') else 1)"; then
    if [ "${FORCE:-}" != "1" ]; then
      echo "A transcode is encoding. Wait, or re-run with FORCE=1."
      exit 2
    fi
    echo "FORCE=1: recreating app during an encode (it will resume)."
  else
    echo "nothing encoding"
  fi
fi

echo "== docker socket gid =="
DOCKER_GID="$(stat -c %g /var/run/docker.sock)"
echo "socket gid: $DOCKER_GID"
touch .env
if grep -q '^DOCKER_GID=' .env; then
  sed -i "s/^DOCKER_GID=.*/DOCKER_GID=$DOCKER_GID/" .env
else
  echo "DOCKER_GID=$DOCKER_GID" >> .env
fi

echo "== build + recreate app/makemkv/whipper =="
docker compose --profile full build app
docker compose --profile full up -d app makemkv whipper-audio

echo "== wait for dashboard =="
for i in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8088/ripper -o /dev/null 2>/dev/null && break
  sleep 2
  if [ "$i" = "30" ]; then
    echo "dashboard did not come up; last app logs:"
    docker logs ripper-service --tail 40
    exit 3
  fi
done
echo "dashboard up"

echo "== tools + socket inside app container =="
docker exec ripper-service sh -c \
  "for t in docker dvd+rw-mediainfo blkid ps; do printf '%s: ' \$t; command -v \$t || echo MISSING; done"
docker exec ripper-service docker ps --format "{{.Names}}" \
  | grep -E "makemkv|whipper" \
  || { echo "app container cannot reach docker socket"; exit 4; }
echo "docker exec from app container works"

echo "== drives in makemkv / whipper =="
for c in makemkv whipper-audio; do
  echo "-- $c"
  docker exec "$c" sh -c "ls /dev/sr* /dev/sg* 2>/dev/null" || true
done

echo "== start all workers =="
for w in ripper-1 ripper-2 ripper-3; do
  curl -s -X POST http://127.0.0.1:8088/api/ripping/start \
    -H "Content-Type: application/json" \
    -d "{\"worker\":\"$w\"}"
  echo
done
sleep 8
echo "== worker status =="
curl -s http://127.0.0.1:8088/api/ripping/status \
  -o /tmp/worker-status.json
python3 - <<'PY'
import json
data = json.load(open("/tmp/worker-status.json"))
for w in data["workers"]:
    print(w["worker"], w["device"], w["status"], "pid", w.get("pid"))
print("running:", data["running"], "of", data["count"])
assert data["running"] == data["count"] == 3, "not all workers running"
PY
echo "== worker log heads =="
for w in ripper-1 ripper-2 ripper-3; do
  echo "-- $w"
  tail -n 3 "system/workers/$w/rip-cycle.log" 2>/dev/null || true
done
echo "WORKER_FIX_OK"
echo "All three watchers are running. Insert discs to test ripping;"
echo "each drive rips independently through the makemkv container."
