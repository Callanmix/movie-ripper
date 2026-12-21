#!/usr/bin/env bash
# Step 3.3: backfill station/queue/review into canonical DB.
# Dry-run by default (includes reconciliation report); --apply to write.
# Optional owned list: OWNED_CSV=/path/list.csv OWNED_SOURCE=have-list \
#   OWNED_STATE=keep bash scripts/phase3-backfill.sh --apply
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
args=()
if [[ -n "${OWNED_CSV:-}" ]]; then
  args+=(--owned-csv "$OWNED_CSV" --owned-source "${OWNED_SOURCE:-owned-list}"
         --owned-state "${OWNED_STATE:-unknown}")
fi
if [[ "${1:-}" == "--apply" ]]; then
  python3 -m canonical backfill "${args[@]}"
else
  python3 -m canonical backfill --dry-run "${args[@]}"
fi
