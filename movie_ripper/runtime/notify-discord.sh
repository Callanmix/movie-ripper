#!/bin/bash

# Usage:
#   ./notify-discord.sh "message"
#   ./notify-discord.sh "message" /path/to/attachment.jpg

WEBHOOK_URL="https://discord.com/api/webhooks/1395528653823283302/dSyUbvCsYVkfUCeO_uNxXzVB9rKy-aWq2ukVNAwAA8qI0EO7V-iVA3hPq4WjMJavkMa7"

WORKER_ID="${MOVIE_RIPPER_WORKER_ID:-${MOVIE_RIPPER_WORKER_NAME:-default}}"
MESSAGE="$1"
ATTACHMENT_PATH="${2:-}"

if [[ -n "$WORKER_ID" && "$WORKER_ID" != "default" ]]; then
  MESSAGE="[$WORKER_ID] $MESSAGE"
fi

if [[ -z "$WEBHOOK_URL" || "$WEBHOOK_URL" == *"YOUR_WEBHOOK_URL_HERE"* ]]; then
  echo "❌ Error: You need to set your Discord webhook URL inside notify-discord.sh"
  exit 1
fi

if [[ -z "$MESSAGE" ]]; then
  echo "❌ Error: No message provided"
  exit 1
fi

JSON_PAYLOAD=$(python3 -c 'import json,sys; print(json.dumps({"content": sys.argv[1]}))' "$MESSAGE")

if [[ -n "$ATTACHMENT_PATH" && -f "$ATTACHMENT_PATH" ]]; then
  curl -X POST \
       -F "payload_json=$JSON_PAYLOAD" \
       -F "file=@$ATTACHMENT_PATH" \
       "$WEBHOOK_URL"
else
  curl -H "Content-Type: application/json" \
       -X POST \
       -d "$JSON_PAYLOAD" \
       "$WEBHOOK_URL"
fi
