#!/usr/bin/env bash
# Read-only rip-worker diagnostic. Pipe from the laptop repo:
#   Get-Content scripts\worker-diag.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
# Start two workers in the dashboard first, then run this.
set -uo pipefail
cd ~/services/ripper

echo "== worker status API =="
curl -s http://127.0.0.1:8088/api/ripping/status || true
echo
echo "== pid files =="
for f in system/pids/*.pid; do
  [ -e "$f" ] && echo "$f: $(cat "$f")"
done
echo "== rip-cycle processes in app container =="
docker exec ripper-service sh -c \
  "ps -eo pid,ppid,stat,etime,args | grep -E 'rip-cycle|rip-once|makemkvcon' | grep -v grep" \
  || echo "(none or ps missing)"
echo "== per-worker logs (tail) =="
for d in system/workers/*/; do
  echo "-- $d"
  ls -la "$d" 2>/dev/null | head -8
  tail -n 15 "$d/rip-cycle.log" 2>/dev/null || echo "(no rip-cycle.log)"
done
echo "== shared default log (tail) =="
docker exec ripper-service sh -c \
  "tail -n 25 /app/movie_ripper/next/logs/default/rip-cycle.log 2>/dev/null; ls -la /app/movie_ripper/next/logs/ 2>/dev/null" \
  || echo "(no default log)"
echo "== tools inside app container =="
docker exec ripper-service sh -c \
  "for t in docker dvd+rw-mediainfo blkid eject mountpoint setsid; do printf '%s: ' \$t; command -v \$t || echo MISSING; done; ls -l /var/run/docker.sock 2>/dev/null || echo 'docker.sock: MISSING'"
echo "== drives seen by app / makemkv / whipper =="
for c in ripper-service makemkv whipper-audio; do
  echo "-- $c"
  docker exec "$c" sh -c "ls -l /dev/sr* /dev/sg* 2>/dev/null" \
    || echo "(container not running)"
done
echo "== containers =="
docker ps --format "{{.Names}} {{.Status}}" | grep -E "ripper|makemkv|whipper" || true
echo "WORKER_DIAG_DONE"
