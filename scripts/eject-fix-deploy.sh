#!/usr/bin/env bash
# rip-cycle ejects itself after completed rips (whipper eject
# fails in its container). Recreating app stops rip workers.
# Refuses while a transcode is encoding (FORCE=1 skips).
#   Get-Content scripts\eject-fix-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -euo pipefail
cd ~/services/ripper
git pull --ff-only
grep -q "attempting eject" movie_ripper/runtime/rip-cycle.sh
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
docker compose build app
docker compose up -d app
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8010/health >/dev/null 2>&1; then
    echo "control API up"
    break
  fi
  sleep 2
done
curl -fsS http://127.0.0.1:8010/health
echo
echo "EJECT_FIX_DONE"
echo "Restart workers from the Ripper page."
