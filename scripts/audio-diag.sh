#!/usr/bin/env bash
# Read-only audio-CD rip diagnostic. Pipe from the laptop repo:
#   Get-Content scripts\audio-diag.sh | ssh callanmix@callanmix.duckdns.org "tr -d '\r' | bash -s"
set -uo pipefail
cd ~/services/ripper

echo "== latest run logs =="
for w in ripper-1 ripper-2 ripper-3; do
  latest=$(ls -td "system/workers/$w/runs/"*/ 2>/dev/null | head -1)
  [ -n "$latest" ] || continue
  echo "-- $w $latest"
  tail -n 40 "$latest/rip-once.stdout.log" 2>/dev/null || true
  tail -n 20 "$latest/rip.log" 2>/dev/null || true
done
echo "== whipper container =="
docker exec whipper-audio sh -c \
  "id; ls -l /dev/sr* /dev/sg* 2>/dev/null; whipper --version 2>&1 | head -2; ls -ld /music /home/cd-ripper/.config/whipper 2>&1"
echo "== cdparanoia TOC per sg device =="
for sg in /dev/sg2 /dev/sg3 /dev/sg4; do
  echo "-- $sg"
  docker exec whipper-audio timeout 10 cdparanoia -d "$sg" -Q 2>&1 | head -15
done
echo "AUDIO_DIAG_DONE"
