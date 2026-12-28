#!/usr/bin/env bash
# Ripper page activity detail + failed-disc guard fix.
# Recreating app stops rip workers; restart them from the page.
# Refuses while a transcode is encoding (FORCE=1 skips).
#   Get-Content scripts\worker-detail-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -euo pipefail
cd ~/services/ripper
git pull --ff-only
grep -q "already handled (guard)" movie_ripper/runtime/rip-cycle.sh
grep -q "merge_cycle_status" app/control-service.py
grep -q "clear-guard" station/dashboard.py
grep -q "data-worker-activity" canonical/web.py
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
echo "== wait for control API =="
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8010/health >/dev/null 2>&1; then
    echo "control API up"
    break
  fi
  sleep 2
done
curl -fsS http://127.0.0.1:8010/health
echo
echo "== worker status payload (phase/detail should be present) =="
curl -fsS http://127.0.0.1:8010/api/workers/status | python3 -m json.tool | head -60
echo "WORKER_DETAIL_DONE"
echo "Restart workers from the Ripper page; ripper-2 should show"
echo "the guard detail with a Retry disc button for the CD in sr0."
