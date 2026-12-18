#!/usr/bin/env bash
# Phase 1: export the running v2 code (only) as a tarball for the laptop.
# Excludes secrets, databases, logs, backups, output, and nested .git.
# Run on houseserver as callanmix. Then scp the tarball to the laptop.
set -euo pipefail

ROOT="/home/callanmix/services/movie-ripper"
OUT="${1:-$HOME/v2-baseline.tgz}"

tar -czf "$OUT" -C "$ROOT" \
  --exclude='v2/.git' \
  --exclude='v2/.env' \
  --exclude='v2/output' \
  --exclude='v2/next' \
  --exclude='v2/runtime/logs' \
  --exclude='v2/system/database/*.db*' \
  --exclude='*/__pycache__' \
  --exclude='*.bak*' \
  --exclude='*.log' \
  v2 docker-compose.yml

echo "Wrote $OUT"
ls -lh "$OUT"
sha256sum "$OUT"
echo "Files in tarball: $(tar -tzf "$OUT" | wc -l)"
echo "Sanity check (should print nothing):"
tar -tzf "$OUT" | grep -E '(^|/)\.env$|\.db($|-)|_private_data|\.MakeMKV' || true
