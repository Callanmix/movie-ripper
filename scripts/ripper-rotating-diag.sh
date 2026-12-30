#!/usr/bin/env bash
# Read-only diag for: 2 of 3 rippers going, Blu-ray (ASUS) not,
# and "one drive always errors, but not always the same one".
# No disc probes, no eject, no container restarts -- safe to run
# while rips are in progress. Prints no env values/secrets.
set +e
echo "== when =="; date -Is; hostname

echo "== server checkout =="
cd "$HOME/services/ripper" 2>/dev/null && {
  git rev-parse --short HEAD 2>&1
  git status --short 2>&1 | head -30
  cd - >/dev/null
}

echo "== worker status API =="
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -m json.tool 2>&1 | head -80

echo "== drive registry =="
cat "$HOME/services/ripper/data/drive-registry.json" 2>/dev/null | head -60

echo "== optical drives: model / sg / usb path =="
for b in /sys/block/sr*; do
  [ -e "$b" ] || continue
  name=$(basename "$b")
  echo "-- /dev/$name vendor=$(cat "$b/device/vendor" 2>/dev/null) model=$(cat "$b/device/model" 2>/dev/null) sg=$(ls "$b/device/scsi_generic" 2>/dev/null | head -1)"
  echo "   syspath=$(readlink -f "$b/device" 2>/dev/null)"
  udevadm info --query=property --name="/dev/$name" 2>/dev/null \
    | grep -E '^(ID_MODEL|ID_PATH|ID_BUS|ID_USB_DRIVER)=' 
  ls -l "/dev/$name" 2>/dev/null
done
ls -l /dev/disk/by-id/ 2>/dev/null | grep -iE 'sr|ASUS|MATSHITA|slimtype|optical' | head -20

echo "== usb topology =="
lsusb -t 2>&1
lsusb 2>&1
echo "-- usb devices: speed / autosuspend --"
for d in /sys/bus/usb/devices/[0-9]*-[0-9]*; do
  [ -f "$d/product" ] || continue
  echo "$(basename "$d") product=$(cat "$d/product" 2>/dev/null) speed=$(cat "$d/speed" 2>/dev/null) power/control=$(cat "$d/power/control" 2>/dev/null) autosuspend_delay_ms=$(cat "$d/power/autosuspend_delay_ms" 2>/dev/null)"
done

echo "== kernel: usb resets/disconnects since 2026-12-29 21:29, counts by device =="
journalctl -k --since '2026-12-29 21:29' --no-pager 2>/dev/null \
  | grep -E 'usb [0-9]+-[0-9]+:.*(reset|disconnect|error|not accepting|not responding)' \
  | sed -E 's/.*(usb [0-9]+-[0-9]+):.*/\1/' | sort | uniq -c | sort -rn
echo "-- kernel tail: usb/sr/sg/uas/ext4/io errors (last 50) --"
journalctl -k --since '2026-12-29 21:29' --no-pager 2>/dev/null \
  | grep -iE 'usb [0-9]+-[0-9]+:|sr[0-9]+|sg[0-9]+|uas_|EXT4-fs.*(error|warning)|I/O error, dev sd' \
  | tail -50

echo "== containers =="
docker ps -a --format '{{.Names}} | {{.Status}}' 2>&1 \
  | grep -iE 'ripper|whipper|makemkv|jellyfin|radarr|sonarr'
for c in ripper-service makemkv whipper-audio; do
  echo "-- $c restarts/started --"
  docker inspect -f 'restarts={{.RestartCount}} started={{.State.StartedAt}} oom={{.State.OOMKilled}}' "$c" 2>&1
  echo "-- $c processes --"
  docker top "$c" 2>&1 | grep -iE 'makemkv|whipper|cdrdao|cdparanoia|rip-|guiserver|PID' | head -25
done

echo "== who holds the drives =="
fuser -v /dev/sr* /dev/sg* 2>&1 | head -30

echo "== media mount =="
findmnt -no SOURCE,TARGET,FSTYPE,OPTIONS /mnt/jellyfin 2>&1
df -h /mnt/jellyfin 2>&1 | tail -2

echo "== per-worker recent runs + errors =="
for w in "$HOME/services/ripper/system/workers"/ripper-*; do
  [ -d "$w" ] || continue
  echo "### $(basename "$w")"
  echo "-- status.json --"; cat "$w/status.json" 2>/dev/null; echo
  echo "-- last runs (runs.ndjson tail 8) --"; tail -8 "$w/runs.ndjson" 2>/dev/null
  echo "-- rip-cycle.log errors (last 25) --"
  grep -iE 'error|fail|timeout|reset|no medium|not ready|permission denied|input/output' \
    "$w/rip-cycle.log" 2>/dev/null | tail -25
  echo "-- rip-cycle.log tail 10 --"; tail -10 "$w/rip-cycle.log" 2>/dev/null
  cur=$(readlink -f "$w/current-run" 2>/dev/null)
  if [ -n "$cur" ] && [ -f "$cur/rip.log" ]; then
    echo "-- current run: $cur --"
    grep -iE 'error|fail|timeout|read error|copy complete|titles saved' "$cur/rip.log" 2>/dev/null | tail -20
    tail -5 "$cur/rip.log" 2>/dev/null
  fi
done

echo "RIPPER_ROTATING_DIAG_DONE"
