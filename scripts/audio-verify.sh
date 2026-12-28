#!/usr/bin/env bash
# Prove both wrappers end to end with the disc in the ASUS (sr0).
#   Get-Content scripts\audio-verify.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper
echo "== cdrdao read-toc via wrapper (sr0) =="
docker exec whipper-audio sh -c 'rm -f /tmp/test.toc; timeout 60 cdrdao read-toc --device /dev/sr0 --driver generic-mmc:0x20000 /tmp/test.toc > /tmp/readtoc.log 2>&1; echo "cdrdao rc: $?"; ls -l /tmp/test.toc; head -5 /tmp/test.toc'
echo "== cdparanoia via wrapper (sr0, should be instant) =="
docker exec whipper-audio timeout 15 cdparanoia -d /dev/sr0 -Q 2>&1 | head -8
echo "AUDIO_VERIFY_DONE"
