#!/usr/bin/env bash
# Post-swap verification: container ownership, ports, drive mapping
# inside containers, VAAPI, transcode queue state. Read-only.
set -u
echo "== containers =="
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}' | grep -E 'makemkv|whipper|review|ripper' || echo "none matched"
for c in ripper-service makemkv whipper-audio movie-ripper-review-app; do
  docker inspect -f "$c project={{index .Config.Labels \"com.docker.compose.project\"}} service={{index .Config.Labels \"com.docker.compose.service\"}}" "$c" 2>/dev/null || echo "$c MISSING"
done
echo "== ports =="
for u in http://127.0.0.1:8088/ http://127.0.0.1:8010/health http://127.0.0.1:5005/; do
  echo "$u -> $(curl -s -o /dev/null -w '%{http_code}' "$u" || echo fail)"
done
echo "== drives inside makemkv =="
docker exec makemkv sh -c 'ls -l /dev/sr* /dev/sg* 2>/dev/null' || echo "exec failed"
echo "== drives inside whipper-audio =="
docker exec whipper-audio sh -c 'ls -l /dev/sr* /dev/sg* 2>/dev/null' || echo "exec failed"
echo "== app: dri + identity =="
docker exec ripper-service sh -c 'id; ls -l /dev/dri' || echo "exec failed"
echo "== transcode queue =="
docker exec ripper-service python3 -m station --config /app/config.toml status || echo "status failed"
echo "== dashboard api (first 1500 chars) =="
curl -s http://127.0.0.1:8088/api/status | head -c 1500; echo
echo "== disk =="
df -h /mnt/jellyfin / 2>/dev/null | cat
echo "VERIFY_DONE"
