#!/usr/bin/env bash
# Phase 0: expose the Goodix GXFP3200 SPI fingerprint sensor to userspace.
# Reversible: unbind + rm the udev rule to undo everything here.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase0"
DEV=spi-GXFP3200:00

mkdir -p "$OUT"
cd "$OUT" || exit 1
rm -f ./*.dat ./*.dsl

echo "== 1. dumping ACPI tables =="
acpidump -b >acpidump.log 2>&1
iasl -d ./*.dat >iasl.log 2>&1
ls -1 ./*.dsl 2>/dev/null | tr '\n' ' '; echo

echo "== 2. GPIO controller map =="
cat /sys/kernel/debug/gpio >gpio-debug.txt 2>/dev/null || echo "debugfs gpio unavailable" >gpio-debug.txt

echo "== 3. loading spidev =="
modprobe spidev && echo "spidev loaded"

echo "== 4. installing udev rule =="
install -m 0644 "$PROJ/60-goodix-spidev.rules" /etc/udev/rules.d/60-goodix-spidev.rules
udevadm control --reload-rules

echo "== 5. binding $DEV to spidev =="
if [ -e "/sys/bus/spi/devices/$DEV/driver" ]; then
	echo "already bound to: $(basename "$(readlink -f "/sys/bus/spi/devices/$DEV/driver")")"
else
	echo spidev >"/sys/bus/spi/devices/$DEV/driver_override"
	echo "$DEV" >/sys/bus/spi/drivers/spidev/bind 2>bind-error.txt
	if [ -s bind-error.txt ]; then echo "BIND FAILED: $(cat bind-error.txt)"; else echo "bind ok"; fi
fi

echo "== 6. resulting device nodes =="
ls -l /dev/spidev* 2>&1 | tee spidev-nodes.txt

echo "== 7. SPI parameters as configured by the kernel =="
for f in /sys/bus/spi/devices/"$DEV"/*; do
	[ -f "$f" ] && printf '%s = %s\n' "$(basename "$f")" "$(cat "$f" 2>/dev/null)"
done | tee spi-attrs.txt

dmesg | tail -30 >dmesg-tail.txt

chown -R skinny:skinny "$OUT"
chmod -R a+rX "$OUT"
echo "== done; artifacts in $OUT =="
