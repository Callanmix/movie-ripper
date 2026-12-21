#!/usr/bin/env bash
# Full-file hw-decode downscale: does it fail mid-file, and does a
# bigger surface pool prevent it? (60s segments all passed.)
set -u
SRC=$(docker exec ripper-service python3 -c "import sqlite3;print(sqlite3.connect('/data/station.db').execute('SELECT path FROM jobs WHERE id=6622').fetchone()[0])")
echo "SRC=$SRC"
run_variant() {
  label=$1; shift
  echo "== $label =="
  start=$(date +%s)
  docker exec ripper-service ffmpeg -nostdin -hide_banner -loglevel error -y \
    -vaapi_device /dev/dri/renderD128 "$@" \
    -hwaccel vaapi -hwaccel_output_format vaapi -i "$SRC" \
    -map 0:v:0 -vf 'scale_vaapi=w=-2:h=720:format=nv12' \
    -c:v hevc_vaapi -qp 25 -map 0:a:0 -c:a aac -b:a 96k -ac 2 \
    -f matroska "/data/profile-test/full-$label.mkv" 2>&1 | tail -3
  echo "wall=$(( $(date +%s) - start ))s"
  docker exec ripper-service sh -c "ls -lh /data/profile-test/full-$label.mkv 2>/dev/null || echo NO_OUTPUT; ffprobe -v error -show_entries format=duration -of csv=p=0 /data/profile-test/full-$label.mkv 2>/dev/null"
}
run_variant a-current
run_variant b-extra16 -extra_hw_frames 16
echo "VAAPI_FULL_DONE"
