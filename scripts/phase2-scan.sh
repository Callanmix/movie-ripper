#!/usr/bin/env bash
# Verify post-swap state, then scan Movies into the transcode queue.
# Scan only probes/queues; the worker will not encode until 22:00
# window (or a manual one-job test). Read-mostly: writes station.db.
set -u
echo "== containers =="
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}' | grep -E 'makemkv|whipper|review|ripper' || true
for c in ripper-service makemkv whipper-audio movie-ripper-review-app; do
  docker inspect -f "$c project={{index .Config.Labels \"com.docker.compose.project\"}} service={{index .Config.Labels \"com.docker.compose.service\"}}" "$c" 2>/dev/null || echo "$c MISSING"
done
echo "== drives inside makemkv =="
docker exec makemkv sh -c 'ls -l /dev/sr* /dev/sg* 2>/dev/null' || echo "exec failed"
echo "== drives inside whipper-audio =="
docker exec whipper-audio sh -c 'ls -l /dev/sr* /dev/sg* 2>/dev/null' || echo "exec failed"
echo "== disk =="
df -h /mnt/jellyfin / | cat
ls -ld /mnt/jellyfin/Media-hevc /mnt/jellyfin/Media-originals 2>&1 || true

echo "== scan (probes every movie file, may take a few minutes) =="
docker exec ripper-service python3 -m station --config /app/config.toml scan
echo "== queue counts =="
docker exec ripper-service python3 -m station --config /app/config.toml status
echo "== first 10 in encode order =="
docker exec ripper-service python3 - <<'PY'
import sqlite3
c = sqlite3.connect('/data/station.db')
for r in c.execute("SELECT priority, kind, cls, size_bytes, duration, path FROM jobs WHERE status='queued' ORDER BY priority, path LIMIT 10"):
    print(r[0], r[1], r[2], f"{r[3]/1e9:.2f}GB", f"{r[4]/60:.0f}min" if r[4] else '?', r[5])
print('== smallest queued DVD features (good test candidates) ==')
for r in c.execute("SELECT size_bytes, duration, path FROM jobs WHERE status='queued' AND kind='feature' AND cls='dvd' ORDER BY size_bytes LIMIT 5"):
    print(f"{r[0]/1e9:.2f}GB", f"{r[1]/60:.0f}min" if r[1] else '?', r[2])
print('== queued totals by kind/cls ==')
for r in c.execute("SELECT kind, cls, COUNT(*), SUM(size_bytes) FROM jobs WHERE status='queued' GROUP BY kind, cls"):
    print(r[0], r[1], r[2], f"{r[3]/1e9:.1f}GB")
PY
echo "SCAN_DONE"
