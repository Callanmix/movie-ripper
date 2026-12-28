#!/bin/bash
set -euo pipefail

# Usage:
#   notify-discord.sh "message"
#   notify-discord.sh "message" /path/to/attachment
#
# Set DISCORD_EMBED_MODE=1 to send notifications as compact Discord embeds.
# Existing plain-message behavior remains the default.

WEBHOOK_URL="${DISCORD_WEBHOOK_URL:-}"
WORKER_ID="${MOVIE_RIPPER_WORKER_ID:-${MOVIE_RIPPER_WORKER_NAME:-default}}"
MESSAGE="${1:-}"
ATTACHMENT_PATH="${2:-}"

if [[ -n "$WORKER_ID" && "$WORKER_ID" != "default" && "$MESSAGE" != "[$WORKER_ID] "* ]]; then
  MESSAGE="[$WORKER_ID] $MESSAGE"
fi

if [[ -z "$WEBHOOK_URL" || "$WEBHOOK_URL" == *"YOUR_WEBHOOK_URL_HERE"* ]]; then
  echo "DISCORD_WEBHOOK_URL is not set; skipping notification" >&2
  exit 0
fi

if [[ -z "$MESSAGE" ]]; then
  echo "❌ Error: No message provided" >&2
  exit 1
fi

if [[ "${DISCORD_EMBED_MODE:-1}" == "1" ]]; then
  python3 - "$MESSAGE" "$WORKER_ID" "${MOVIE_RIPPER_RUN_ID:-}" "${DISCORD_EMBED_COLOR:-}" > "${TMPDIR:-/tmp}/movie-ripper-discord-payload.$$.json" <<'PY'
import json, sys
message, worker, run_id, color = sys.argv[1:]
lines = message.splitlines()
title = lines[0][:256] if lines else "Movie Ripper"
description = "\n".join(lines[1:] if len(lines) > 1 else lines)[:4096]
if title.startswith('[') and '] ' in title:
    title = title.split('] ', 1)[1]
low = message.lower()
if any(x in low for x in ('error', 'failed', 'failure', 'unable', '❌')):
    default_color = 15158332
elif any(x in low for x in ('pending review', 'review', '🟡')):
    default_color = 16776960
elif any(x in low for x in ('complete', 'success', 'finished', '🎉', '✅')):
    default_color = 5763719
else:
    default_color = 3447003
try:
    color_value = int(color) if color else default_color
except ValueError:
    color_value = default_color
embed = {"title": title, "description": description, "color": color_value}
fields = []
if worker and worker != 'default': fields.append({"name":"Worker","value":worker,"inline":True})
if run_id: fields.append({"name":"Run","value":run_id,"inline":True})
if fields: embed["fields"] = fields
payload = {"embeds":[embed]}
print(json.dumps(payload))
PY
  if [[ -n "$ATTACHMENT_PATH" && -f "$ATTACHMENT_PATH" ]]; then
    curl -fsS --connect-timeout 3 --max-time 10 -X POST \
      -F "payload_json=$(cat ${TMPDIR:-/tmp}/movie-ripper-discord-payload.$$.json)" \
      -F "file=@$ATTACHMENT_PATH" \
      "$WEBHOOK_URL" >/dev/null
  else
    curl -fsS --connect-timeout 3 --max-time 10 -H "Content-Type: application/json" -X POST --data-binary @${TMPDIR:-/tmp}/movie-ripper-discord-payload.$$.json "$WEBHOOK_URL" >/dev/null
  fi
  rm -f ${TMPDIR:-/tmp}/movie-ripper-discord-payload.$$.json
  exit 0
fi

JSON_PAYLOAD=$(python3 -c 'import json,sys; print(json.dumps({"content":sys.argv[1]}))' "$MESSAGE")
if [[ -n "$ATTACHMENT_PATH" && -f "$ATTACHMENT_PATH" ]]; then
  curl -fsS --connect-timeout 3 --max-time 10 -X POST -F "payload_json=$JSON_PAYLOAD" -F "file=@$ATTACHMENT_PATH" "$WEBHOOK_URL" >/dev/null
else
  curl -fsS --connect-timeout 3 --max-time 10 -H "Content-Type: application/json" -X POST -d "$JSON_PAYLOAD" "$WEBHOOK_URL" >/dev/null
fi
