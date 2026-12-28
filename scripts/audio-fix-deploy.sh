#!/usr/bin/env bash
# Bake cdrdao-wrapper into whipper-audio image (bind mount lost +x,
# PATH skipped it, real cdrdao got /dev/srN -> EROFS).
# Keep audio discs out / workers stopped during recreate.
#   Get-Content scripts\audio-fix-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -euo pipefail
cd ~/services/ripper
git pull --ff-only
grep -q "scsi_generic" movie_ripper/runtime/audio-cd/cdrdao-wrapper
grep -q "COPY cdrdao-wrapper" movie_ripper/runtime/audio-cd/Dockerfile
grep -q "COPY cdparanoia-wrapper" movie_ripper/runtime/audio-cd/Dockerfile
if grep -q "cdrdao-wrapper:/usr/local/bin/cdrdao" docker-compose.yml; then
  echo "FAIL: compose still bind-mounts wrapper over baked copy" >&2
  exit 1
fi
docker compose --profile full build whipper-audio
docker compose --profile full up -d whipper-audio
sleep 2
echo "== wrapper in container =="
docker exec whipper-audio sh -c 'ls -l /usr/local/bin/cdrdao /usr/local/bin/cdparanoia; command -v cdrdao cdparanoia; test -x /usr/local/bin/cdrdao && test -x /usr/local/bin/cdparanoia && echo WRAPPERS_EXECUTABLE'
echo "== devices =="
docker exec whipper-audio sh -c 'ls /dev/sr* /dev/sg* 2>/dev/null || true'
echo "== read-toc via wrapper (sr0, disc in ASUS proves it) =="
set +e
docker exec whipper-audio sh -c 'cdrdao read-toc --device /dev/sr0 \
  --driver generic-mmc /tmp/test.toc > /tmp/readtoc.log 2>&1; echo $? > /tmp/readtoc.rc'
docker exec whipper-audio sh -c 'cat /tmp/readtoc.log'
rc=$(docker exec whipper-audio cat /tmp/readtoc.rc)
set -e
echo "read-toc rc: $rc"
docker exec whipper-audio sh -c 'ls -l /tmp/test.toc 2>&1; head -5 /tmp/test.toc 2>/dev/null; rm -f /tmp/test.toc'
if [[ "$rc" == "0" ]]; then
  echo "READ_TOC_OK"
else
  echo "READ_TOC_FAILED_OR_NO_DISC (error above should name an sg device, not sr0)"
fi
echo "AUDIO_FIX_DONE"
