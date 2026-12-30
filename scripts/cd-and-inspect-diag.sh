#!/usr/bin/env bash
# Are the audio CD rips moving? Why did RoboCop inspect exit 143?
# Read-only. No probes against drives that are ripping.
set +e
echo "== when =="; date -Is

echo "== worker status =="
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("phase"), w.get("detail"), "| last:", w.get("last_log_line")) for w in d["workers"]]' 2>&1

for w in ripper-1 ripper-3; do
  dir="$HOME/services/ripper/system/workers/$w"
  echo "### $w"
  cur=$(readlink -f "$dir/current-run" 2>/dev/null)
  echo "current_run=$cur"
  ls -l --time-style=full-iso "$cur/rip.log" "$cur/rip-once.stdout.log" 2>/dev/null
  echo "-- rip.log tail 15 --"; tail -15 "$cur/rip.log" 2>/dev/null
  echo "-- track lines in rip.log --"
  grep -E 'ripping track|giving up|Reading track|Verifying|track [0-9]+ of' "$cur/rip.log" 2>/dev/null | tail -10
done

echo "== whipper container processes + tmp wav sizes =="
docker top whipper-audio 2>&1 | head -20
docker exec whipper-audio sh -c 'ls -lh /tmp/*.wav 2>/dev/null; ls -lt /music 2>/dev/null | head -5' 2>&1
echo "-- whipper cpu/io (host pids) --"
for p in $(pgrep -f 'whipper cd' 2>/dev/null); do
  echo "pid=$p $(cat /proc/$p/status 2>/dev/null | grep -E '^State:') $(grep -E 'read_bytes|write_bytes' /proc/$p/io 2>/dev/null | tr '\n' ' ')"
done

echo "== RoboCop inspect failure =="
rdir="$HOME/services/ripper/system/workers/ripper-2/runs/ripper-2_20261230_104808_57959_ROBOCOP_2014"
ls -l --time-style=full-iso "$rdir" 2>/dev/null
echo "-- inspect.log tail 40 --"; tail -40 "$rdir/inspect.log" 2>/dev/null
echo "-- rip-once.stdout.log tail 20 --"; tail -20 "$rdir/rip-once.stdout.log" 2>/dev/null
echo "-- rip-cycle.log tail 15 --"
tail -15 "$HOME/services/ripper/system/workers/ripper-2/rip-cycle.log" 2>/dev/null

echo "== makemkv processes (orphan inspect?) =="
docker top makemkv 2>&1 | grep -iE 'makemkv|PID' | head -15
fuser -v /dev/sr* /dev/sg* 2>&1 | head -20

echo "== kernel usb resets since 10:45 =="
journalctl -k --since '2026-12-30 10:45' --no-pager 2>/dev/null \
  | grep -E 'usb [0-9]+-[0-9]+: reset' \
  | sed -E 's/.*(usb [0-9]+-[0-9]+):.*/\1/' | sort | uniq -c
echo "(no lines = zero resets)"

echo "CD_AND_INSPECT_DIAG_DONE"
