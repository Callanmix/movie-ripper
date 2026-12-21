#!/usr/bin/env bash
# Phase 2 container swap. Run on the server as callanmix at a disc
# boundary (drives empty, no rip active). Host rip-cycle workers keep
# polling; this swaps the containers underneath them.
# Rollback if verification fails:
#   cd ~/services/ripper && docker compose --profile full down
#   cd ~/services/movie-ripper && docker compose up -d makemkv review-app
#   cd ~/services/movie-ripper/v2 && docker compose -f audio-cd-compose.yml up -d audio-cd
#   cd ~/services/ripper && docker compose up -d app
set -u
cd ~/services/ripper || exit 1

 echo "== preflight"
services=$(docker compose --profile full config --services)
echo "$services"
for s in app makemkv whipper-audio review; do
  echo "$services" | grep -qx "$s" || { echo "ABORT: service $s missing from compose"; exit 1; }
done
# makemkvcon guiserver is the always-on GUI server inside the makemkv
# container, not a rip; defunct entries are zombies. Exclude both or
# this preflight can never pass (seen 2026-12-20 boundary check).
active=$(pgrep -af 'makemkvcon|whipper|cd-paranoia|rip-once' \
  | grep -v 'makemkvcon guiserver' | grep -v '<defunct>' || true)
if [ -n "$active" ]; then
  echo "ABORT: a rip process is active:"
  echo "$active"
  exit 1
fi
echo "no active rip processes"

stamp=$(date +%Y%m%d-%H%M%S)
mkdir -p ~/ripper-backups
 docker inspect makemkv whipper-audio movie-ripper-review-app ripper-service \
  > ~/ripper-backups/phase2-pre-swap-$stamp.json 2>/dev/null || true
echo "pre-swap inspect saved: ~/ripper-backups/phase2-pre-swap-$stamp.json"

 echo "== stopping old v2 containers"
docker stop makemkv whipper-audio movie-ripper-review-app
docker rm makemkv whipper-audio movie-ripper-review-app

 echo "== starting full profile"
docker compose --profile full up -d

 echo "== waiting for HTTP"
for i in $(seq 1 30); do
  d=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8088/ || true)
  c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8010/health || true)
  r=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5005/ || true)
  echo "try $i dashboard=$d control=$c review=$r"
  if [ "$d" = 200 ] && [ "$c" = 200 ] && { [ "$r" = 200 ] || [ "$r" = 302 ]; }; then
    break
  fi
  sleep 2
done

 echo "== containers"
docker ps --filter name=ripper-service --filter name=makemkv \
  --filter name=whipper-audio --filter name=movie-ripper-review-app \
  --format '{{.Names}} {{.Image}} {{.Status}}'
for c in ripper-service makemkv whipper-audio movie-ripper-review-app; do
  docker inspect -f "$c project={{index .Config.Labels \"com.docker.compose.project\"}} service={{index .Config.Labels \"com.docker.compose.service\"}}" "$c"
done

 echo "== VAAPI inside app container"
docker exec ripper-service sh -c 'id; ls -l /dev/dri'
docker exec ripper-service ffmpeg -hide_banner -loglevel error \
  -vaapi_device /dev/dri/renderD128 -f lavfi \
  -i testsrc2=size=1280x720:rate=30:duration=3 \
  -vf 'format=nv12,hwupload' -c:v hevc_vaapi -qp 24 -f null - \
  && echo VAAPI_IN_CONTAINER_OK || echo VAAPI_IN_CONTAINER_FAILED

 echo "SWAP_DONE dashboard=$d control=$c review=$r"
