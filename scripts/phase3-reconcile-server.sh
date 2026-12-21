#!/usr/bin/env bash
# Reconcile server-side edits (dashboard wiring, compose patches from
# the Dec 21 deploy) back to git: those changes now live in the repo,
# so back the server diff up, discard it, and fast-forward.
set -euo pipefail
cd "${RIPPER_DIR:-$HOME/services/ripper}"
mkdir -p "$HOME/ripper-backups"
stamp=$(date +%Y%m%d-%H%M%S)
if [[ -n "$(git status --porcelain -- station/dashboard.py docker-compose.yml Dockerfile)" ]]; then
  git diff -- station/dashboard.py docker-compose.yml Dockerfile \
    > "$HOME/ripper-backups/server-diff-$stamp.patch"
  echo "server diff backed up to ~/ripper-backups/server-diff-$stamp.patch"
  git checkout -- station/dashboard.py docker-compose.yml Dockerfile
else
  echo "no server-side edits to reconcile"
fi
git pull --ff-only
echo "RECONCILE_OK $(git rev-parse --short HEAD)"
