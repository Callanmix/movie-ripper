#!/usr/bin/env bash
# Compare software decode (current worker) vs VAAPI hw decode:
# same 300s segment, temp curve + wall time, cooldown between.
set -u
SRC=$(docker exec ripper-service python3 -c "import sqlite3;print(sqlite3.connect('/data/station.db').execute(\"SELECT path FROM jobs WHERE kind='feature' AND cls='bluray' ORDER BY path LIMIT 1\").fetchone()[0])")
hottest() {
  for d in /sys/class/hwmon/hwmon*; do
    n=$(cat "$d/name" 2>/dev/null)
    case "$n" in k10temp|amdgpu) awk '{print $1/1000}' "$d/temp1_input";; esac
  done | sort -rn | head -1
}
cooldown() {
  echo "cooling down to <65C..."
  for i in $(seq 1 30); do
    t=$(hottest); echo "  ${t}C"
    awk "BEGIN{exit !($t < 65)}" && break
    sleep 10
  done
}
run_test() {
  label=$1; shift
  cooldown
  echo "== $label =="
  start=$(date +%s)
  docker exec -d ripper-service ffmpeg -nostdin -hide_banner -loglevel error -y \
    -vaapi_device /dev/dri/renderD128 "$@" -ss 1800 -t 300 -i "$SRC" \
    -map 0:v:0 -vf "$VF" -c:v hevc_vaapi -qp 20 -an \
    -f matroska "/data/profile-test/thermal-$label.mkv"
  peak=0
  for i in $(seq 0 40); do
    t=$(hottest)
    peak=$(awk "BEGIN{print ($t>$peak)?$t:$peak}")
    procs=$(docker exec ripper-service sh -c 'pgrep ffmpeg | wc -l')
    echo "t=$((i*5))s hottest=${t}C load1=$(awk '{print $1}' /proc/loadavg) ffmpeg=$procs"
    if [ "$procs" = "0" ] && [ "$i" -gt 0 ]; then break; fi
    sleep 5
done
  echo "$label wall=$(( $(date +%s) - start ))s peak=${peak}C"
  docker exec ripper-service ls -lh "/data/profile-test/thermal-$label.mkv" || echo "NO OUTPUT - encode failed"
}
VF='format=nv12,hwupload' run_test swdecode
VF='scale_vaapi=w=1920:h=1080:format=nv12' run_test hwdecode -hwaccel vaapi -hwaccel_output_format vaapi
echo "THERMAL3_DONE"
