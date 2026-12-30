#!/usr/bin/env bash
# After a physical change on the ASUS/OWC path (reseat, port,
# cable, power): where did it land, is it still resetting,
# can it see a disc? Read-only; ripper-2 should be stopped.
set +e
echo "== when =="; date -Is
dev=$(readlink -f /dev/disk/by-id/usb-ASUS_BC-12D2HT_*-0:0 2>/dev/null)
echo "asus_device=$dev"
lsusb -t 2>&1 | grep -A1 -E 'Bus 00[367]'
lsusb 2>&1 | grep -iE '7825|OWC|Other World|Initio'
if [ -n "$dev" ]; then
  udevadm info --query=property --name="$dev" 2>/dev/null \
    | grep -E '^(ID_MODEL|ID_PATH|ID_USB_DRIVER)='
  lsblk -o NAME,TYPE,SIZE,LABEL,FSTYPE "$dev" 2>&1
fi
echo "-- counting usb resets for 30s --"
start=$(date '+%Y-%m-%d %H:%M:%S')
sleep 30
journalctl -k --since "$start" --no-pager 2>/dev/null \
  | grep -E 'usb [0-9]+-[0-9]+: reset' \
  | sed -E 's/.*(usb [0-9]+-[0-9]+):.*/\1/' | sort | uniq -c | sort -rn
echo "(no lines above = zero resets in 30s)"
if [ -n "$dev" ]; then
  echo "-- mediainfo $dev --"
  timeout 20 dvd+rw-mediainfo "$dev" 2>&1 | head -25
fi
echo "ASUS_PHYSICAL_CHECK_DONE"
