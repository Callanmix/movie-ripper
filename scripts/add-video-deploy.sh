#!/usr/bin/env bash
# Add Video (YouTube -> Kids TV) deploy + verify.
# Run on the server via the CRLF-safe pipe from the laptop repo:
#   Get-Content scripts\add-video-deploy.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
# Refuses to recreate the app container while a transcode is
# encoding (FORCE=1 overrides). Does not touch rip workers, the
# transcode queue, or its PAUSE/window state.
set -euo pipefail
cd ~/services/ripper

echo "== git pull =="
git pull --ff-only
git log --oneline -3

echo "== transcode check =="
if curl -fsS http://127.0.0.1:8088/api/status -o /tmp/ripper-status.json 2>/dev/null; then
  if python3 -c "import json,sys; sys.exit(0 if json.load(open('/tmp/ripper-status.json')).get('current') else 1)"; then
    if [ "${FORCE:-}" != "1" ]; then
      echo "A transcode is encoding right now. Wait for it to finish,"
      echo "or re-run with FORCE=1 in the ssh command environment."
      exit 2
    fi
    echo "FORCE=1: recreating app during an encode (it will resume)."
  else
    echo "nothing encoding"
  fi
else
  echo "dashboard not answering (continuing; deploy may fix it)"
fi

echo "== Kids TV folder =="
mkdir -p "/mnt/jellyfin/Media/Kids TV"
ls -ld "/mnt/jellyfin/Media/Kids TV"

echo "== build + recreate app only =="
docker compose build app
docker compose up -d app

echo "== wait for dashboard =="
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8088/add-video -o /tmp/add-video.html 2>/dev/null; then
    break
  fi
  sleep 2
  if [ "$i" = "30" ]; then
    echo "dashboard did not come up; last app logs:"
    docker logs ripper-service --tail 40
    exit 3
  fi
done
grep -q "av-url" /tmp/add-video.html && echo "Add Video page renders"
for page in overview library lookup transcode ripper health settings; do
  code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:8088/$page")
  echo "/$page -> $code"
  [ "$code" = "200" ] || exit 4
done

echo "== yt-dlp + deno in container =="
docker exec ripper-service /app/venv/bin/yt-dlp --version
docker exec ripper-service deno --version | head -1
docker exec ripper-service ffmpeg -version | head -1

echo "== downloads API + DB table =="
curl -fsS http://127.0.0.1:8088/api/downloads -o /tmp/downloads.json
python3 - <<'PY'
import json
data = json.load(open("/tmp/downloads.json"))
print("yt-dlp:", data["ytdlp_version"])
print("kids_tv_root:", data["kids_tv_root"])
print("library:", data["library"])
print("jobs:", len(data["jobs"]))
assert data["ytdlp_version"] not in ("", "not installed")
PY
docker exec ripper-service python3 -c "
from canonical.db import open_canonical, current_version
con = open_canonical()
print('schema version:', current_version(con))
print('download_jobs:', con.execute(
    'SELECT COUNT(*) FROM download_jobs').fetchone()[0])
"

echo "ADD_VIDEO_OK"
echo "Next: open the dashboard -> Add Video. If a banner says the"
echo "Kids TV library is not in Jellyfin yet, click Create. Then"
echo "paste a PBS KIDS video, Fetch, check name/quality, Download."
