#!/usr/bin/env bash
# Stop ripper-1 and ripper-3 (wedged CD rips) via control API.
# Script file because PowerShell mangles inline JSON over ssh.
set +e
for w in ripper-1 ripper-3; do
  echo -n "$w: "
  curl -s --max-time 20 -X POST \
    http://127.0.0.1:8010/api/workers/stop \
    -H 'Content-Type: application/json' \
    -d "{\"worker\":\"$w\"}"
  echo
done
sleep 3
echo "-- whipper processes left --"
docker top whipper-audio 2>&1 | grep -E 'whipper|cd-paranoia' \
  || echo "(none)"
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("status"), w.get("phase")) for w in d["workers"]]'
echo "STOP_CD_WORKERS_DONE"
