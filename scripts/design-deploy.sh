#!/usr/bin/env bash
# Design-system dashboard deploy: pull, rebuild app, verify pages
# and that drive cards server-render with Start/Stop controls.
set -u
cd ~/services/ripper || exit 1
git pull --ff-only || exit 1
docker compose build app || exit 1
docker compose up -d app || exit 1
for i in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8088/overview >/dev/null 2>&1 && break
  sleep 2
done
fail=0
for p in overview library lookup transcode ripper health settings \
         styleguide; do
  code=$(curl -s -o /dev/null -w '%{http_code}' \
    "http://127.0.0.1:8088/$p")
  echo "$p $code"
  [ "$code" = "200" ] || fail=1
done
code=$(curl -s -o /dev/null -w '%{http_code}' \
  http://127.0.0.1:8088/drives)
echo "drives-redirect $code"
[ "$code" = "302" ] || fail=1
ripper=$(curl -fsS http://127.0.0.1:8088/ripper)
for needle in "MATSHITA" "ASUS" "data-rip='start'" "data-rip='stop'" \
              "Drives &amp; workers"; do
  if printf '%s' "$ripper" | grep -qF "$needle"; then
    echo "ripper contains: $needle"
  else
    echo "ripper MISSING: $needle"
    fail=1
  fi
done
if printf '%s' "$ripper" | grep -qE ' on(click|change)='; then
  echo "ripper HAS inline handlers (regression)"
  fail=1
else
  echo "ripper: no inline handlers"
fi
transcode=$(curl -fsS http://127.0.0.1:8088/transcode)
printf '%s' "$transcode" | grep -qF "tempChart(d.temps" \
  && echo "transcode: temp chart wired" \
  || { echo "transcode: temp chart MISSING"; fail=1; }
curl -fsS http://127.0.0.1:8088/api/drives
echo
if [ "$fail" = "0" ]; then echo DESIGN_DEPLOY_OK; else
  echo DESIGN_DEPLOY_FAILED; exit 1; fi
