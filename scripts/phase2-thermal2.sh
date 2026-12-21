#!/usr/bin/env bash
# Sustained-load thermal test: container sensor view + 5-minute
# encode segment (300s of film) with temp/load sampling.
set -u
echo "== hwmon inside app container =="
docker exec ripper-service sh -c 'for d in /sys/class/hwmon/hwmon*; do echo "$(cat $d/name 2>/dev/null) $(cat $d/temp1_input 2>/dev/null) $d"; done'
echo "== station temps schema + recent =="
docker exec -i ripper-service python3 - <<'PY'
import sqlite3, time
c = sqlite3.connect('/data/station.db')
print(c.execute("SELECT sql FROM sqlite_master WHERE name='temps'").fetchone())
cols = [r[1] for r in c.execute('PRAGMA table_info(temps)')]
print('cols', cols)
for r in c.execute('SELECT * FROM temps ORDER BY ts DESC LIMIT 5'):
    print(r)
print('meta:', c.execute('SELECT * FROM meta').fetchall())
PY
echo "== 300s-of-film encode, sampling every 10s =="
SRC=$(docker exec ripper-service python3 -c "import sqlite3;print(sqlite3.connect('/data/station.db').execute(\"SELECT path FROM jobs WHERE kind='feature' AND cls='bluray' ORDER BY path LIMIT 1\").fetchone()[0])")
START=$(date +%s)
docker exec -d ripper-service ffmpeg -nostdin -hide_banner -loglevel error -y \
  -vaapi_device /dev/dri/renderD128 -ss 1800 -t 300 -i "$SRC" \
  -map 0:v:0 -vf 'format=nv12,hwupload' -c:v hevc_vaapi -qp 20 -an \
  -f matroska /data/profile-test/thermal-test2.mkv
for i in $(seq 0 36); do
  hottest=$(for d in /sys/class/hwmon/hwmon*; do
    n=$(cat "$d/name" 2>/dev/null)
    case "$n" in k10temp|amdgpu)
      awk '{print $1/1000}' "$d/temp1_input";;
    esac; done | sort -rn | head -1)
  running=$(docker exec ripper-service sh -c 'pgrep -c ffmpeg || echo 0')
  echo "t=$((i*10))s hottest=${hottest}C load1=$(awk '{print $1}' /proc/loadavg) ffmpeg_procs=$running"
  if [ "$running" = "0" ] && [ "$i" -gt 0 ]; then break; fi
  sleep 10
done
echo "wall_seconds=$(( $(date +%s) - START ))"
docker exec ripper-service ls -lh /data/profile-test/thermal-test2.mkv

echo "THERMAL2_DONE"
