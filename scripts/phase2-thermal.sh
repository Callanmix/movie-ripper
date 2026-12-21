#!/usr/bin/env bash
# Thermal diagnostic: which sensors, idle temp, recorded temps,
# and temp curve during one 90s VAAPI encode (like the worker).
set -u
echo "== cpu =="; grep -m1 'model name' /proc/cpuinfo; nproc; uptime
echo "== hwmon sensors now =="
for d in /sys/class/hwmon/hwmon*; do
  name=$(cat "$d/name" 2>/dev/null)
  for f in "$d"/temp*_input; do
    [ -e "$f" ] || continue
    label=$(cat "${f%_input}_label" 2>/dev/null || echo "")
    crit=$(cat "${f%_input}_crit" 2>/dev/null || echo "")
    echo "$name $label $(awk '{printf "%.1f", $1/1000}' "$f")C crit=$crit $f"
  done
done
echo "== fans =="
for d in /sys/class/hwmon/hwmon*; do
  for f in "$d"/fan*_input; do
    [ -e "$f" ] && echo "$(cat $d/name) $(basename $f) $(cat $f) rpm"
  done
done
echo "== station recorded temps (monitor, while paused) =="
docker exec -i ripper-service python3 - <<'PY'
import sqlite3, time
c = sqlite3.connect('/data/station.db')
try:
    rows = c.execute("SELECT COUNT(*), MIN(temp), MAX(temp), AVG(temp) FROM temps").fetchone()
    print('count/min/max/avg:', rows)
    for r in c.execute("SELECT ts, temp, state FROM temps ORDER BY ts DESC LIMIT 5"):
        print(time.strftime('%H:%M:%S', time.localtime(r[0])), r[1], r[2])
except Exception as e:
    print('temps query failed:', e)
PY
echo "== 90s encode, temp every 5s =="
SRC=$(docker exec ripper-service python3 -c "import sqlite3;print(sqlite3.connect('/data/station.db').execute(\"SELECT path FROM jobs WHERE kind='feature' AND cls='bluray' ORDER BY path LIMIT 1\").fetchone()[0])")
echo "source: $SRC"
docker exec -d ripper-service ffmpeg -nostdin -hide_banner -loglevel error -y \
  -vaapi_device /dev/dri/renderD128 -ss 1800 -t 90 -i "$SRC" \
  -map 0:v:0 -vf 'format=nv12,hwupload' -c:v hevc_vaapi -qp 20 -an \
  -f matroska /data/profile-test/thermal-test.mkv
for i in $(seq 0 18); do
  hottest=$(for d in /sys/class/hwmon/hwmon*; do
    n=$(cat "$d/name" 2>/dev/null)
    case "$n" in k10temp|zenpower|coretemp|amdgpu)
      for f in "$d"/temp*_input; do awk '{print $1/1000}' "$f"; done;;
    esac; done | sort -rn | head -1)
  load=$(awk '{print $1}' /proc/loadavg)
  echo "t=$((i*5))s hottest=${hottest}C load1=$load"
  sleep 5
done
echo "== after =="
docker exec ripper-service ls -lh /data/profile-test/thermal-test.mkv 2>/dev/null || echo "no output file"
echo "THERMAL_DONE"
