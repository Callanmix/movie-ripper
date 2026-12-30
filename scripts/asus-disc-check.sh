#!/usr/bin/env bash
# ASUS /dev/sr0 says no medium but a disc is in it.
# Close tray, wait for spin-up, re-probe. Read-only except tray close.
set +e
echo "== when =="; date -Is
probe() {
  echo "-- probe $1 --"
  python3 - <<'PY'
import fcntl, os
try:
    fd = os.open("/dev/sr0", os.O_RDONLY | os.O_NONBLOCK)
    print("CDROM_DRIVE_STATUS=", fcntl.ioctl(fd, 0x5326, 0), "(1=no disc 2=tray open 3=reading 4=disc ok)")
    print("CDROM_DISC_STATUS=", fcntl.ioctl(fd, 0x5327, 0))
    os.close(fd)
except Exception as e:
    print("ioctl error", repr(e))
PY
  timeout 20 blkid -p /dev/sr0; echo "blkid rc=$?"
  lsblk -o NAME,TYPE,SIZE,LABEL,FSTYPE /dev/sr0 2>&1
}
probe before
echo "== closing tray (eject -t) =="
timeout 15 eject -t -v /dev/sr0 2>&1; echo "eject-t rc=$?"
sleep 8
probe after-close
echo "== mediainfo in app container =="
docker exec ripper-service sh -c 'timeout 20 dvd+rw-mediainfo /dev/sr0; echo mediainfo_rc=$?' 2>&1
echo "== kernel sr0 last 15 min =="
journalctl -k --since "-15 min" --no-pager 2>/dev/null | grep -iE 'sr0|sg2' | tail -30
echo "== ripper-2 status + log tail =="
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status 2>&1 | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(w["worker"], w.get("phase"), w.get("detail")) for w in d["workers"]]' 2>&1
tail -6 ~/services/ripper/system/workers/ripper-2/rip-cycle.log 2>/dev/null
echo "ASUS_DISC_CHECK_DONE"
