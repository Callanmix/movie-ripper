#!/usr/bin/env bash
# Why does hw-decode + scale_vaapi downscale fail with
# "Cannot allocate memory" (job 6622) when same-size scale_vaapi
# worked in thermal3? Test 60s segments, one variable at a time.
set -u
SRC=$(docker exec ripper-service python3 -c "import sqlite3;print(sqlite3.connect('/data/station.db').execute('SELECT path FROM jobs WHERE id=6622').fetchone()[0])")
echo "SRC=$SRC"
docker exec ripper-service mkdir -p /data/profile-test
run_variant() {
  label=$1; shift
  echo "== $label =="
  docker exec ripper-service ffmpeg -nostdin -hide_banner -loglevel error -y \
    -vaapi_device /dev/dri/renderD128 "$@" \
    -f matroska "/data/profile-test/scale-$label.mkv" 2>&1 | tail -3
  docker exec ripper-service sh -c "ls -lh /data/profile-test/scale-$label.mkv 2>/dev/null || echo NO_OUTPUT"
}
BASE=(-hwaccel vaapi -hwaccel_output_format vaapi -t 60 -i "$SRC" -map 0:v:0)
# A: current worker shape, downscale + audio
run_variant a-current "${BASE[@]}" -vf 'scale_vaapi=w=-2:h=720:format=nv12' \
  -c:v hevc_vaapi -qp 25 -map 0:a:0 -c:a aac -b:a 96k -ac 2
# B: bigger decoder surface pool for the filter
run_variant b-extra16 -extra_hw_frames 16 "${BASE[@]}" \
  -vf 'scale_vaapi=w=-2:h=720:format=nv12' \
  -c:v hevc_vaapi -qp 25 -map 0:a:0 -c:a aac -b:a 96k -ac 2
# C: downscale, no audio (mux-queue surface starvation?)
run_variant c-noaudio "${BASE[@]}" -vf 'scale_vaapi=w=-2:h=720:format=nv12' \
  -c:v hevc_vaapi -qp 25 -an
# D: no scale at all (thermal3 shape, with audio)
run_variant d-noscale "${BASE[@]}" -c:v hevc_vaapi -qp 25 \
  -map 0:a:0 -c:a aac -b:a 96k -ac 2
echo "VAAPI_SCALE_DONE"
