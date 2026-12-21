#!/usr/bin/env bash
# Pause the transcode worker (so the 22:00 window does not start an
# untested full-library run), then report queue composition.
set -u
docker exec ripper-service touch /data/PAUSE && echo "PAUSE file set - worker will not pick jobs"
sleep 6
docker exec ripper-service python3 -m station --config /app/config.toml status
docker exec -i ripper-service python3 - <<'PY'
import sqlite3
c = sqlite3.connect('/data/station.db')
def show(title, sql):
    print('==', title, '==')
    for r in c.execute(sql):
        print('  ', r)
show('queued by kind/cls (count, GB, hours)', """SELECT kind, cls, COUNT(*),
  ROUND(SUM(size_bytes)/1e9,1), ROUND(SUM(duration)/3600,1)
  FROM jobs WHERE status='queued' GROUP BY kind, cls ORDER BY kind, cls""")
show('queued by source codec', """SELECT json_extract(info,'$.vcodec'), COUNT(*),
  ROUND(SUM(size_bytes)/1e9,1) FROM jobs WHERE status='queued'
  GROUP BY 1 ORDER BY 2 DESC""")
show('first 5 in encode order', """SELECT priority, kind, cls,
  ROUND(size_bytes/1e9,2), ROUND(duration/60), path FROM jobs
  WHERE status='queued' ORDER BY priority, path LIMIT 5""")
show('smallest queued DVD features', """SELECT ROUND(size_bytes/1e9,2),
  ROUND(duration/60), json_extract(info,'$.height'), path FROM jobs
  WHERE status='queued' AND kind='feature' AND cls='dvd'
  ORDER BY size_bytes LIMIT 5""")
show('smallest queued Blu-ray features', """SELECT ROUND(size_bytes/1e9,2),
  ROUND(duration/60), json_extract(info,'$.height'), path FROM jobs
  WHERE status='queued' AND kind='feature' AND cls='bluray'
  ORDER BY size_bytes LIMIT 5""")
show('worker meta', "SELECT key, value FROM meta")
PY
echo "QUEUE_DONE"
