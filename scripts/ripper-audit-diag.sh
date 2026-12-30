#!/usr/bin/env bash
# Read-only ripper audit diagnostic. Prints no secret values:
# .env is reported as key names only, plus a short allowlist of
# device/path/gid variables whose values are not credentials.
set +e
cd "$HOME/services/ripper" 2>/dev/null || cd ~/services/ripper
echo "== when / where =="
date -Is; hostname; pwd
echo "== host optical devices =="
ls -ln /dev/sr* /dev/sg* 2>&1
ls -l /dev/disk/by-id/ 2>&1 | grep -iE 'sr|cd|dvd|asus|matshita|slimtype|usb' 
echo "-- sysfs sr drives --"
for d in /sys/class/block/sr*; do
  [ -e "$d" ] || continue
  echo "$d vendor=$(cat $d/device/vendor 2>/dev/null) model=$(cat $d/device/model 2>/dev/null) sg=$(ls $d/device/scsi_generic 2>/dev/null)"
done
ls /sys/class/block/ | grep -E '^sr' 
echo "== usb tree =="
lsusb -t 2>&1
lsusb 2>&1
echo "-- usb power/autosuspend --"
for p in /sys/bus/usb/devices/*/power/control; do
  dev=$(dirname "$(dirname "$p")")
  echo "$dev product=$(cat $dev/product 2>/dev/null) control=$(cat $p 2>/dev/null) autosuspend=$(cat $dev/power/autosuspend 2>/dev/null) runtime=$(cat $dev/power/runtime_status 2>/dev/null)"
done
echo "== kernel usb/optical log since 10:30 today =="
journalctl -k --since "10:30" --no-pager 2>/dev/null | grep -iE 'usb|sr[0-9]|sg[0-9]|disconnect|reset|over-current|error -71|uas|scsi' | tail -80
echo "(journal rc ${PIPESTATUS[0]}; if empty, dmesg follows)"
dmesg -T 2>/dev/null | grep -iE 'usb|sr[0-9]|sg[0-9]|disconnect|reset|over-current|error -71' | tail -40
echo "== who holds sr/sg (host) =="
fuser -v /dev/sr* /dev/sg* 2>&1
echo "== docker containers =="
docker ps -a --format '{{.Names}} {{.Status}} {{.Image}}' 2>&1 | grep -iE 'ripper|makemkv|whipper'
for c in ripper-service makemkv whipper-audio; do
  echo "-- inspect $c --"
  docker inspect -f 'created={{.Created}} started={{.State.StartedAt}} user={{.Config.User}} groupadd={{json .HostConfig.GroupAdd}} devices={{json .HostConfig.Devices}} cgroup={{json .HostConfig.DeviceCgroupRules}} caps={{json .HostConfig.CapAdd}}' "$c" 2>&1
  docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}} ({{.Mode}}){{println}}{{end}}' "$c" 2>&1 | grep -E '/dev|docker.sock|output|music|workers|pids|database|config'
  echo "-- inside $c: id/devices/ps --"
  docker exec "$c" sh -c 'id; ls -ln /dev/sr* /dev/sg* 2>&1; ls /sys/class/block 2>/dev/null | grep -E "^sr"; ps aux 2>/dev/null | grep -iE "makemkv|whipper|cdrdao|cdparanoia|rip-cycle" | grep -v grep' 2>&1
done
echo "== app container tools =="
docker exec ripper-service sh -c 'for t in jq docker eject blkid dvd+rw-mediainfo curl timeout flock; do printf "%s: " "$t"; command -v "$t" || echo MISSING; done; ls -la /app/movie_ripper/.env 2>&1; ls -ln /var/run/docker.sock' 2>&1
echo "== env pins (allowlisted non-secret vars, app container) =="
docker exec ripper-service sh -c 'for v in RIP_WORKERS RIP_DEVICE MAKEMKV_DISC_PATH AUDIO_CD_SG_DEVICE MOVIE_RIPPER_MAKEMKV_DEV_BIND DOCKER_GID CDROM_GID PUID PGID RIPPER_OUTPUT MUSIC_ROOT MOVIE_RIPPER_QUEUE_DB MOVIE_RIPPER_OUTPUT_DIR MOVIE_RIPPER_LOG_ROOT; do eval "echo $v=\${$v-<unset>}"; done' 2>&1
echo "== server .env key names only =="
if [ -f .env ]; then sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' .env | sort; else echo "no .env in $(pwd)"; fi
echo "== worker status API =="
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status 2>&1; echo
echo "== drive registry =="
cat data/drive-registry.json 2>&1; echo
echo "== per-worker status files =="
for w in system/workers/ripper-*; do
  [ -d "$w" ] || continue
  echo "-- $w --"; ls -ln "$w" | head -20
  cat "$w/status.json" 2>/dev/null; echo
  cat "$w/.status.json" 2>/dev/null; echo
  echo "guard token: $(cat $w/completed-disc-token 2>/dev/null || cat $w/disc-token 2>/dev/null || echo none-found)"
  echo "-- last 25 lines rip-cycle.log --"; tail -25 "$w/rip-cycle.log" 2>/dev/null
  echo "-- current-run files --"; ls -ln "$w/current-run" 2>/dev/null
  echo "-- last 25 lines current rip.log --"; tail -25 "$w/current-run/rip.log" 2>/dev/null
  echo "-- last 15 lines rip-once.stdout.log --"; tail -15 "$w/current-run/rip-once.stdout.log" 2>/dev/null
done
echo "== ownership / sizes =="
stat -c '%n uid=%u gid=%g mode=%a' /var/run/docker.sock system/workers system/pids data 2>&1
du -sh system/workers/* data/*.db* 2>/dev/null
echo "== recent runs (newest run dirs) =="
ls -dt system/workers/ripper-*/runs/* 2>/dev/null | head -12
for r in $(ls -dt system/workers/ripper-*/runs/* 2>/dev/null | head -6); do
  echo "-- $r --"; ls "$r"; cat "$r/result.json" 2>/dev/null; echo; tail -8 "$r/rip.log" 2>/dev/null
done
echo "RIPPER_AUDIT_DIAG_DONE"
