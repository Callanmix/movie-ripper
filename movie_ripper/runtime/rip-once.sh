#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LOCAL_RIP_ONCE_CORE="$SCRIPT_DIR/rip-once-core.sh"
RIP_ONCE_SCRIPT="${MOVIE_RIPPER_RIP_ONCE_SCRIPT:-$LOCAL_RIP_ONCE_CORE}"

if [[ -f "$RIP_ONCE_SCRIPT" ]]; then
  exec bash "$RIP_ONCE_SCRIPT" "$@"
fi

echo "No working rip-once script found for V2 runtime" >&2
echo "Tried: $RIP_ONCE_SCRIPT" >&2
exit 1
