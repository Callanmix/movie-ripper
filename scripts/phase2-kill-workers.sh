#!/usr/bin/env bash
# Kill all host rip-cycle workers (Callan approved 2026-12-20: nothing
# ripping, away for a week, rip test deferred) and inventory drives.
# Does not touch containers. Workers are restarted manually later;
# nothing should respawn them — if something does, we want to see it.
set -u
echo "== rip-cycle processes before =="
pgrep -af 'runtime/rip-cycle.sh' || echo "none"

pids=$(pgrep -f 'runtime/rip-cycle.sh' || true)
if [ -n "$pids" ]; then
  echo "== sending TERM to: $pids"
  kill $pids 2>/dev/null || true
  for i in 1 2 3 4 5; do
    sleep 1
    pgrep -f 'runtime/rip-cycle.sh' >/dev/null || break
  done
  left=$(pgrep -f 'runtime/rip-cycle.sh' || true)
  if [ -n "$left" ]; then
    echo "== still alive, sending KILL to: $left"
    kill -9 $left 2>/dev/null || true
    sleep 1
  fi
fi
echo "== rip-cycle processes after =="
pgrep -af 'runtime/rip-cycle.sh' || echo "none - all workers stopped"

echo "== optical drives the server sees =="
ls -l /dev/sr* /dev/sg* 2>/dev/null || echo "no sr/sg devices"
echo "-- by-id:"
ls -l /dev/disk/by-id/ 2>/dev/null | grep -iE 'usb|ata' | grep -viE 'part[0-9]' || true
echo "-- sg pairing (sg -> sr):"
for d in /sys/class/scsi_generic/sg*; do
  [ -e "$d" ] || continue
  echo "$(basename $d) -> $(ls $d/device/block 2>/dev/null || echo '?') $(cat $d/device/vendor 2>/dev/null) $(cat $d/device/model 2>/dev/null)"
done
echo "-- lsusb:"
lsusb 2>/dev/null || echo "lsusb unavailable"

echo "== containers (unchanged by this script) =="
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E 'makemkv|whipper|review|ripper' || echo "none matched"
echo "KILL_WORKERS_DONE"
