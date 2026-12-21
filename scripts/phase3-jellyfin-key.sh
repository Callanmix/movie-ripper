#!/usr/bin/env bash
# Create/adopt the dedicated 'ripper' Jellyfin API key and update
# .env (backup first, values never printed). Then recreate the app
# container so it picks the new key up.
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
python3 -m canonical jellyfin-key
echo "Recreate the app container to use the new key:"
echo "  docker compose up -d --build app"
