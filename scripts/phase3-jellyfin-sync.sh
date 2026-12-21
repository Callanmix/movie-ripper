#!/usr/bin/env bash
# Step 3.2: Jellyfin Movies sync. Dry-run by default; pass --apply to write.
# Run on houseserver from ~/services/ripper (or pipe over ssh).
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
if [[ "${1:-}" == "--apply" ]]; then
  python3 -m canonical sync-jellyfin
  echo "-- idempotence re-run (must show zero changes) --"
  python3 -m canonical sync-jellyfin
else
  python3 -m canonical sync-jellyfin --dry-run
fi
