#!/usr/bin/env bash
# Step 3.8 (partial): canonical DB verification gate.
# Integrity, counts, reconcile, health, lookup spot checks, backup.
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
python3 -m canonical check
python3 -m canonical status
python3 -m canonical reconcile
python3 -m canonical sync-integrations
python3 -m canonical health
python3 -m canonical lookup "Crash"
python3 -m canonical backup
echo "PHASE3_VERIFY_DONE"
