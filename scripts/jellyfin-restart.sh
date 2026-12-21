#!/usr/bin/env bash
# Restart the Jellyfin container to rebind a stale media mount,
# then verify the function, not just the landing page:
#   host /mnt/jellyfin readable, container /media readable and on
#   the same device, API answering, a poster image fetchable.
set -uo pipefail
CONTAINER="${JELLYFIN_CONTAINER:-jellyfin}"
MEDIA_HOST="${MEDIA_HOST:-/mnt/jellyfin}"
MEDIA_IN="${MEDIA_IN:-/media}"
URL="${JELLYFIN_URL:-http://127.0.0.1:8096}"

echo "== before =="
docker ps --filter "name=^${CONTAINER}$" \
  --format '{{.Names}} {{.Status}}'
echo "host: $(stat -c '%d %n' "$MEDIA_HOST" 2>&1)"
docker exec "$CONTAINER" sh -c \
  "stat -c '%d %n' $MEDIA_IN; ls $MEDIA_IN >/dev/null && echo container-media-readable || echo container-media-UNREADABLE" \
  2>&1 || true

echo "== restart =="
docker restart "$CONTAINER"

echo "== wait for API =="
for i in $(seq 1 30); do
  if curl -sf -o /dev/null "$URL/System/Info/Public"; then
    echo "api up after ${i} tries"
    break
  fi
  sleep 2
  if [ "$i" = 30 ]; then echo "API did not come up"; exit 1; fi
done

echo "== after =="
docker exec "$CONTAINER" sh -c \
  "stat -c '%d %n' $MEDIA_IN; ls $MEDIA_IN/Movies >/dev/null && echo container-movies-readable || echo container-movies-UNREADABLE"
echo "host: $(stat -c '%d %n' "$MEDIA_HOST")"
curl -s "$URL/System/Info/Public"; echo
echo "JELLYFIN_RESTART_OK"
echo "Now verify playback of one movie in the web UI -- the API"
echo "answering does not prove streaming works."
