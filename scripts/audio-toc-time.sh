#!/usr/bin/env bash
# Time a full cdrdao read-toc (pregap analysis is slow) and check
# what read-toc args whipper itself passes.
#   Get-Content scripts\audio-toc-time.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper
echo "== whipper read-toc args (source) =="
docker exec whipper-audio sh -c 'grep -rn "read-toc\|fast-toc\|generic-mmc" /usr/lib/python3/dist-packages/whipper/ | head -10'
echo "== full read-toc, timed (ceiling 600s) =="
docker exec whipper-audio sh -c 'rm -f /tmp/test.toc; start=$(date +%s); timeout 600 cdrdao read-toc --device /dev/sr0 --driver generic-mmc:0x20000 /tmp/test.toc > /tmp/readtoc.log 2>&1; rc=$?; echo "cdrdao rc: $rc  elapsed: $(( $(date +%s) - start ))s"; tail -5 /tmp/readtoc.log; ls -l /tmp/test.toc 2>&1'
echo "AUDIO_TOC_TIME_DONE"
