#!/usr/bin/env bash
# Finger-response capture. RUN THIS YOURSELF IN YOUR OWN TERMINAL:
#
#     sudo ~/Projects/fingerprint/RUN-TOUCH-TEST.sh
#
# It prints live instructions and streams for 45 seconds. Touch and release
# the sensor several times whenever you like during the window - the analysis
# does not depend on when you do it.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase0"
DEV=spi-GXFP3200:00
BUFSIZ=65536

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

# spidev limits a single transfer to its bufsiz parameter (4096 by default).
# A Milan-F image frame is ~9.5 KB, so reload the module with a bigger buffer.
current=$(cat /sys/module/spidev/parameters/bufsiz 2>/dev/null || echo 0)
if [ "$current" -lt "$BUFSIZ" ]; then
	echo "== enlarging spidev buffer: $current -> $BUFSIZ =="
	echo "$DEV" >/sys/bus/spi/drivers/spidev/unbind 2>/dev/null
	modprobe -r spidev 2>/dev/null
	modprobe spidev bufsiz=$BUFSIZ
	echo spidev >"/sys/bus/spi/devices/$DEV/driver_override"
	echo "$DEV" >/sys/bus/spi/drivers/spidev/bind
	echo "   bufsiz now $(cat /sys/module/spidev/parameters/bufsiz)"
fi

if [ ! -e /dev/spidev0.0 ]; then
	echo "/dev/spidev0.0 missing after rebind - aborting" >&2
	exit 1
fi

echo
echo "###########################################################"
echo "#  TOUCH THE FINGERPRINT SENSOR SEVERAL TIMES DURING THE  #"
echo "#  45 SECOND WINDOW THAT STARTS NOW.                      #"
echo "#  Press firmly, hold ~2 s, lift, repeat.                 #"
echo "###########################################################"
echo

GXFP_READ_LEN=9600 GXFP_DURATION=45 \
	python3 "$PROJ/probe/touch_freerun.py" 2>&1 | tee "$OUT/touch-freerun.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/touch-freerun.txt - tell the assistant it is done."
