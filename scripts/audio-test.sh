#!/usr/bin/env bash
# Manual cdrdao/whipper probe. Stop ripper-2 in the dashboard,
# put an audio CD in the ASUS drive (/dev/sr0), then pipe:
#   Get-Content scripts\audio-test.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper

echo "== mounts / tmp in whipper =="
docker exec whipper-audio sh -c \
  "mount | grep -E ' on /dev | on /tmp '; ls -ld /tmp; touch /tmp/probe-test && echo tmp-writable && rm /tmp/probe-test"
echo "== devices app vs whipper =="
echo "-- app"; docker exec ripper-service sh -c "ls /dev/sr* /dev/sg*"
echo "-- whipper"; docker exec whipper-audio sh -c "ls /dev/sr* /dev/sg*"
echo "== cdparanoia sr0 / sg2 =="
docker exec whipper-audio timeout 15 cdparanoia -d /dev/sr0 -Q 2>&1 | head -20
docker exec whipper-audio timeout 15 cdparanoia -d /dev/sg2 -Q 2>&1 | head -20
echo "== cdrdao read-toc via wrapper (sr0) =="
docker exec whipper-audio cdrdao read-toc --device /dev/sr0 \
  --driver generic-mmc /tmp/test.toc 2>&1 | head -30
echo "cdrdao rc: ${PIPESTATUS[0]}"
docker exec whipper-audio sh -c "ls -l /tmp/test.toc 2>&1; head -20 /tmp/test.toc 2>/dev/null"
echo "== cdrdao scanbus =="
docker exec whipper-audio timeout 15 cdrdao scanbus 2>&1 | head -20
echo "AUDIO_TEST_DONE"
