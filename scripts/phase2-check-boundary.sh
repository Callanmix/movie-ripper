#!/usr/bin/env bash
# Read-only: is anything mid-rip right now? Safe to run anytime.
set -uo pipefail
echo "== time =="; date
echo "== rip processes =="
pgrep -af 'rip-cycle|rip-once|makemkvcon|whipper|cdrdao' || echo "none"
echo "== containers =="
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'makemkv|whipper|review|ripper' || echo "none matched"
echo "== drives =="
ls -l /dev/sr* /dev/sg* 2>/dev/null; ls /dev/disk/by-id/ | grep -iE 'ASUS|MATSHITA|DVD|BD' || true
for d in /dev/sr0 /dev/sr1; do
  [ -e "$d" ] && { echo "-- $d holders:"; fuser "$d" 2>&1 || echo "  none"; }
done
echo "== worker status files (newest) =="
find /home/callanmix/services/movie-ripper -name '*status*.json' -mmin -1440 2>/dev/null | head -10 | while read -r f; do
  echo "-- $f ($(stat -c %y "$f"))"; head -c 600 "$f"; echo
done
echo "== recent rip log tails =="
find /home/callanmix/services/movie-ripper -name '*.log' -mmin -120 2>/dev/null | head -5 | while read -r f; do
  echo "-- $f"; tail -3 "$f"
done
echo "== verdict hint =="
# Exclude makemkvcon guiserver (always-on GUI server, not a rip) and zombies.
if pgrep -af 'rip-once|makemkvcon|whipper|cd-paranoia' | grep -v 'makemkvcon guiserver' | grep -v '<defunct>' | grep -q .; then
  echo "BUSY: a rip appears active. Wait for eject/Discord complete."
else
  echo "IDLE-ISH: no active rip process. Still confirm trays/discs visually."
fi
