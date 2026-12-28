#!/usr/bin/env bash
# cdrdao read-toc hung: who holds sr0/sg2, what args whipper uses,
# retry read-toc exactly like whipper (generic-mmc:0x20000).
#   Get-Content scripts\audio-hang-diag.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper
echo "== kill hung test cdrdao in whipper container =="
docker exec whipper-audio sh -c 'pkill -9 cdrdao; echo killed-or-none' || true
sleep 1
echo "== holders of sr0/sg2 (host) =="
fuser -v /dev/sr0 /dev/sg2 2>&1 || true
ps aux | grep -E 'cdrdao|cdparanoia|whipper|rip-cycle|makemkvcon' | grep -v grep || true
echo "== whipper container processes =="
docker exec whipper-audio ps aux 2>/dev/null | head -15
echo "== whipper cdrdao args (source) =="
docker exec whipper-audio grep -n -A3 -B3 "generic-mmc" \
  /usr/lib/python3/dist-packages/whipper/program/cdrdao.py 2>/dev/null || \
docker exec whipper-audio sh -c 'grep -rn "generic-mmc" /usr/lib/python3/dist-packages/whipper/ 2>/dev/null | head'
echo "== read-toc like whipper (timeout 60) =="
docker exec whipper-audio sh -c 'rm -f /tmp/test.toc; timeout 60 cdrdao read-toc --device /dev/sr0 --driver generic-mmc:0x20000 /tmp/test.toc > /tmp/readtoc.log 2>&1; echo "cdrdao rc: $?"; cat /tmp/readtoc.log; ls -l /tmp/test.toc 2>&1'
echo "AUDIO_HANG_DIAG_DONE"
