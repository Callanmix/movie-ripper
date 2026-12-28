#!/usr/bin/env bash
# Ripper P0 fix batch (Dec 28, 2026 audit): jq in image, fresh sg
# resolution (no guessed mappings), manifest provenance, exact-device
# shared-container kills + whipper kill/timeout, .env pin hardening,
# Discord curl timeouts, missing-drive/probe-error status, control
# start/stop locks, cdrom/disk group_add, bounded eject (no power-off
# fallback, whipper eject=never), per-worker RUN_ID, atomic status,
# DVD detection probe order (mediainfo profile before audio probe).
# Recreating app stops rip workers; they are NOT auto-started --
# restart them from the Ripper page. Refuses while a transcode is
# encoding or a worker is mid-rip (FORCE=1 skips both guards).
#   Get-Content scripts\ripper-p0-fix-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -euo pipefail
cd ~/services/ripper
git pull --ff-only

echo "== verify new code landed (exact paths) =="
grep -q "jq" Dockerfile
grep -q "DISK_GID" docker-compose.yml
grep -q "kill_container_whipper_for_device" movie_ripper/runtime/rip-cycle.sh
grep -q "Drive \$DEVICE missing - check USB/power" movie_ripper/runtime/rip-cycle.sh
grep -q "Disc probes failing on \$DEVICE" movie_ripper/runtime/rip-cycle.sh
grep -q "attempting eject" movie_ripper/runtime/rip-cycle.sh
grep -q "validate_manifest_provenance" movie_ripper/runtime/rip-once-core.sh
grep -q "PER_WORKER_ENV_VARS" movie_ripper/runtime/rip-once-core.sh
grep -q "AUDIO_RIP_TIMEOUT:-7200" movie_ripper/runtime/rip-audio-cd.sh
grep -q -- "--max-time 10" movie_ripper/runtime/notify-discord.sh
grep -q "refusing to guess" movie_ripper/runtime/audio-cd/cdrdao-wrapper
grep -q "refusing to guess" movie_ripper/runtime/audio-cd/cdparanoia-wrapper
grep -q "eject = never" movie_ripper/runtime/audio-cd/whipper-config/whipper.conf
grep -q "_worker_lock" app/control-service.py
grep -q "already owned by" app/control-service.py
if grep -q "/dev/sg2" movie_ripper/runtime/rip-cycle.sh \
     movie_ripper/runtime/audio-cd/cdrdao-wrapper \
     movie_ripper/runtime/audio-cd/cdparanoia-wrapper; then
  echo "FAIL: guessed sg mapping still present" >&2
  exit 1
fi
if grep -q "udisksctl" movie_ripper/runtime/rip-cycle.sh; then
  echo "FAIL: power-off eject fallback still present" >&2
  exit 1
fi
echo "markers OK"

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

echo "== active rip check =="
if curl -fsS http://127.0.0.1:8010/api/workers/status -o /tmp/ripper-workers.json 2>/dev/null; then
  if python3 -c "
import json, sys
workers = json.load(open('/tmp/ripper-workers.json')).get('workers', [])
busy = [w for w in workers if w.get('status') == 'running'
        and w.get('phase') in ('ripping', 'copying', 'inspecting',
                               'classifying', 'routing', 'detected')]
for w in busy:
    print('busy:', w.get('worker'), w.get('phase'), w.get('device'))
sys.exit(0 if busy else 1)
"; then
    if [ "${FORCE:-}" != "1" ]; then
      echo "A rip worker is mid-rip. Wait for it to finish, or re-run with FORCE=1 (the rip will be stopped)."
      exit 2
    fi
    echo "FORCE=1: recreating app during a rip (it will be stopped)."
  else
    echo "no worker mid-rip"
  fi
fi

echo "== build + recreate app, makemkv, whipper-audio =="
docker compose --profile full pull makemkv
docker compose --profile full build app whipper-audio
docker compose --profile full up -d app makemkv whipper-audio

echo "== wait for control API =="
up=""
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8010/health >/dev/null 2>&1; then
    echo "control API up"
    up=1
    break
  fi
  sleep 2
done
if [ -z "$up" ]; then
  echo "FAIL: control API did not come up" >&2
  docker compose --profile full ps
  exit 1
fi
curl -fsS http://127.0.0.1:8010/health
echo

echo "== verify jq + tools in app container =="
docker exec ripper-service jq --version
docker exec ripper-service sh -c 'command -v eject timeout curl dvd+rw-mediainfo'

echo "== groups + devices per container =="
for c in ripper-service makemkv whipper-audio; do
  echo "-- $c"
  docker exec "$c" id || true
  docker exec "$c" sh -c 'ls -l /dev/sr* /dev/sg* 2>/dev/null' || echo "  (no sr/sg nodes visible)"
done

echo "== worker status (workers are NOT auto-started) =="
curl -fsS http://127.0.0.1:8010/api/workers/status | python3 -m json.tool | head -60

echo "RIPPER_P0_FIX_DONE"
echo "Restart workers from the Ripper page."
echo "Then check: DVD in the ASUS should show detected/ripping (or a"
echo "probe-error detail), CD eject still works, and a finished disc"
echo "ejects before the Discord message arrives."
