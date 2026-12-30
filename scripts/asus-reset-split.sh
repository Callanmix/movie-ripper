#!/usr/bin/env bash
# Split test for usb 7-1 (ASUS BC-12D2HT on OWC PA023U3) resets:
# 77k resets since 2026-12-29 21:29, drive reports No medium.
# Counts resets in 20s windows: baseline -> ripper-2 stopped ->
# makemkv (GUI/guiserver) stopped -> both restarted.
# Audio CD rips on ripper-1/ripper-3 use whipper-audio and are
# NOT touched. Aborts if a MakeMKV rip is actually running.
set +e

if docker top makemkv 2>/dev/null | grep -q 'makemkvcon.*mkv'; then
  echo "ABORT: a MakeMKV rip is running; not stopping makemkv."
  echo "ASUS_RESET_SPLIT_ABORTED"
  exit 1
fi

count_resets() {
  # $1 label, $2 seconds
  local label="$1" secs="$2" start n other
  start=$(date '+%Y-%m-%d %H:%M:%S')
  sleep "$secs"
  n=$(journalctl -k --since "$start" --no-pager 2>/dev/null \
      | grep -c 'usb 7-1: reset')
  other=$(journalctl -k --since "$start" --no-pager 2>/dev/null \
      | grep -E 'usb [0-9]+-[0-9]+: reset' | grep -vc 'usb 7-1: reset')
  echo "WINDOW $label: usb7-1_resets=$n other_usb_resets=$other (${secs}s)"
}

echo "== when =="; date -Is
count_resets baseline_worker_and_gui_running 20

echo "-- stopping ripper-2 worker only --"
curl -s --max-time 15 -X POST http://127.0.0.1:8010/api/workers/stop \
  -H 'Content-Type: application/json' -d '{"worker":"ripper-2"}'; echo
sleep 5
count_resets ripper2_stopped_gui_running 20

echo "-- stopping makemkv container (GUI/guiserver; CD rips unaffected) --"
docker stop makemkv
sleep 5
count_resets ripper2_and_makemkv_stopped 20

echo "-- probing ASUS once with everything stopped --"
timeout 20 dvd+rw-mediainfo /dev/sr0 2>&1 | head -20; echo "mediainfo_rc=$?"
lsblk -o NAME,TYPE,SIZE,LABEL,FSTYPE /dev/sr0 2>&1

echo "-- restarting makemkv + ripper-2 --"
docker start makemkv
sleep 8
curl -s --max-time 15 -X POST http://127.0.0.1:8010/api/workers/start \
  -H 'Content-Type: application/json' -d '{"worker":"ripper-2"}'; echo
sleep 5
count_resets after_restart 20

echo "-- ripper-1/ripper-3 still ripping? --"
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("phase"), w.get("detail")) for w in d["workers"]]' 2>&1

echo "ASUS_RESET_SPLIT_DONE"
