#!/usr/bin/env bash
# Read-only: why is a DVD in ASUS /dev/sr0 not detected?
# Probes sr0 only; does not touch sr1 (CD rip in progress).
set +e
echo "== when =="; date -Is
echo "== kernel: third drive disappearance =="
journalctl -k --since "2026-12-28 10:30" --no-pager 2>/dev/null | grep -iE 'sr2|sg4|slimtype|disconnect|usb.*detach|over-current' | tail -40
echo "== sr0 block/udev =="
lsblk -o NAME,TYPE,SIZE,LABEL,FSTYPE /dev/sr0 2>&1
udevadm info -q property -n /dev/sr0 2>&1 | grep -iE 'ID_FS|ID_CDROM|DEVNAME|ID_MODEL|ID_VENDOR'
echo "== drive status ioctl sr0 (1=no disc,2=tray open,3=reading,4=disc ok) =="
python3 - <<'PY'
import fcntl, os
for dev in ("/dev/sr0",):
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        print(dev, "CDROM_DRIVE_STATUS=", fcntl.ioctl(fd, 0x5326, 0))
        print(dev, "CDROM_DISC_STATUS=", fcntl.ioctl(fd, 0x5327, 0))
        os.close(fd)
    except Exception as e:
        print(dev, "ioctl error", repr(e))
PY
echo "== blkid sr0 (host) =="
timeout 20 blkid -p /dev/sr0; echo "blkid rc=$?"
echo "== dvd+rw-mediainfo sr0 (app container, as worker sees it) =="
docker exec ripper-service sh -c 'timeout 20 dvd+rw-mediainfo /dev/sr0; echo mediainfo_rc=$?; timeout 20 blkid -p /dev/sr0; echo blkid_rc=$?' 2>&1
echo "== cdparanoia probe sg2 (whipper container, audio probe worker runs first) =="
docker exec whipper-audio sh -c 'timeout 15 cdparanoia -d /dev/sg2 -Q 2>&1 | head -20; echo cdparanoia_done' 2>&1
echo "== makemkvcon info sr0 (timeout 90) =="
docker exec makemkv sh -c 'timeout 90 /opt/makemkv/bin/makemkvcon -r --cache=1 info dev:/dev/sr0 2>&1 | head -40; echo makemkv_info_done' 2>&1
echo "== ripper-2 status now =="
curl -s --max-time 10 http://127.0.0.1:8010/api/workers/status 2>&1 | python3 -m json.tool 2>/dev/null | grep -A6 '"worker": "ripper-2"'
echo "DVD_DETECT_DIAG_DONE"
