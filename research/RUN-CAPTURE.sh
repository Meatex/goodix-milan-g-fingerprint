#!/usr/bin/env bash
# Attempt a real image capture from the Goodix Milan-G sensor.
#
#     sudo ~/Projects/fingerprint/RUN-CAPTURE.sh
#
# Put a finger on the sensor while it runs if you can - but it will capture a
# frame either way, and a blank-platen frame is still proof the path works.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase1"
DEV=spi-GXFP3200:00
BUFSIZ=65536

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

# One frame is 17956 bytes and must be a single CS assertion, so spidev's
# default 4096-byte bufsiz is not enough.
current=$(cat /sys/module/spidev/parameters/bufsiz 2>/dev/null || echo 0)
if [ "$current" -lt "$BUFSIZ" ]; then
	echo "== enlarging spidev buffer: $current -> $BUFSIZ =="
	echo "$DEV" >/sys/bus/spi/drivers/spidev/unbind 2>/dev/null
	modprobe -r spidev 2>/dev/null
	modprobe spidev bufsiz=$BUFSIZ
	echo spidev >"/sys/bus/spi/devices/$DEV/driver_override"
	echo "$DEV" >/sys/bus/spi/drivers/spidev/bind
fi
echo "spidev bufsiz = $(cat /sys/module/spidev/parameters/bufsiz)"

echo
echo "############################################################"
echo "#  PUT A FINGER ON THE SENSOR NOW AND KEEP IT THERE        #"
echo "#  (a frame is captured either way)                        #"
echo "############################################################"
sleep 3

python3 "$PROJ/probe/capture_image.py" "$@" 2>&1 | tee "$OUT/capture.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Artifacts in $OUT (frame-raw.bin, frame.pgm, frame.png)"
