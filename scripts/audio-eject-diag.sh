#!/usr/bin/env bash
# Why didn't the completed CD eject? Whipper log + eject from app.
#   Get-Content scripts\audio-eject-diag.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper
echo "== eject lines in latest ripper-2 run log =="
docker exec ripper-service sh -c 'grep -ri "eject" /app/workers/status/ripper-2/current-run/ 2>/dev/null | head -10; ls /app/workers/status/ripper-2/current-run/'
echo "== who holds sr0/sg2 =="
fuser -v /dev/sr0 /dev/sg2 2>&1 || true
echo "== eject from app container (this should pop the tray) =="
docker exec ripper-service sh -c 'eject /dev/sr0; echo "eject rc: $?"'
sleep 3
echo "== devices after =="
docker exec ripper-service sh -c 'ls /dev/sr* 2>/dev/null; cat /app/workers/status/ripper-2/status.json'
echo "AUDIO_EJECT_DIAG_DONE"
