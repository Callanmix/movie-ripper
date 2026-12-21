#!/usr/bin/env bash
# Post-deploy check: scheduler log, worker slots, page codes, sync age.
set -uo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
echo "== app log (tail) =="
docker logs ripper-service --tail 20
echo "== workers =="
curl -s http://127.0.0.1:8088/api/ripping/status; echo
echo "== pages =="
for p in overview library lookup transcode ripper health settings; do
  printf '%s ' "$p"
  curl -s -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:8088/$p"
done
printf 'root '
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8088/
echo "== last sync / health =="
python3 -m canonical health
echo "PHASE3_CHECK_DONE"
