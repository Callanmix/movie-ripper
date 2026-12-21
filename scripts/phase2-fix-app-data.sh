#!/usr/bin/env bash
# Fix ripper-service crash loop: sqlite unable to open /data/station.db
# (bind mount ~/services/ripper/data/station -> /data, app runs uid 1000).
# Shows ownership, chowns app data dirs to the invoking user, restarts
# only the app container, verifies ports + VAAPI + queue.
set -u
cd ~/services/ripper || exit 1
echo "== invoking user =="; id
echo "== ownership before =="
ls -lan data data/station system system/workers system/pids data/ripper-processed 2>&1 | head -60

echo "== chown app data dirs to $(id -u):$(id -g) =="
mkdir -p data/station data/ripper-processed system/workers system/pids
if chown -R "$(id -u):$(id -g)" data/station data/ripper-processed system/workers system/pids 2>/dev/null; then
  echo "chown OK"
else
  echo "CHOWN_FAILED - files are probably root-owned; trying sudo -n"
  if sudo -n chown -R "$(id -u):$(id -g)" data/station data/ripper-processed system/workers system/pids 2>/dev/null; then
    echo "sudo chown OK"
  else
    echo "NEED_SUDO: run this in an interactive ssh session, then re-run this script:"
    echo "  sudo chown -R $(id -u):$(id -g) ~/services/ripper/data/station ~/services/ripper/data/ripper-processed ~/services/ripper/system/workers ~/services/ripper/system/pids"
    ls -lan data/station
    exit 1
  fi
fi
chmod u+rwX data/station data/ripper-processed system/workers system/pids 2>/dev/null || true
echo "== ownership after =="
ls -lan data/station

echo "== restart app only =="
docker restart ripper-service
echo "== waiting for HTTP =="
for i in $(seq 1 30); do
  d=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8088/ || true)
  c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8010/health || true)
  echo "try $i dashboard=$d control=$c"
  if [ "$d" = 200 ] && [ "$c" = 200 ]; then break; fi
  sleep 2
done
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E 'makemkv|whipper|review|ripper' || true

echo "== VAAPI inside app container =="
docker exec ripper-service sh -c 'id; ls -l /dev/dri' || echo "exec failed"
docker exec ripper-service ffmpeg -hide_banner -loglevel error \
  -vaapi_device /dev/dri/renderD128 -f lavfi \
  -i testsrc2=size=1280x720:rate=30:duration=3 \
  -vf 'format=nv12,hwupload' -c:v hevc_vaapi -qp 24 -f null - \
  && echo VAAPI_IN_CONTAINER_OK || echo VAAPI_IN_CONTAINER_FAILED

echo "== transcode queue =="
docker exec ripper-service python3 -m station --config /app/config.toml status || echo "status failed"
echo "FIX_APP_DONE dashboard=$d control=$c"
