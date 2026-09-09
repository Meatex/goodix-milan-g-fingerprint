#!/usr/bin/env bash
# End-to-end test of the goodixspi libfprint driver against the real sensor.
#
#     sudo ~/Projects/fingerprint/RUN-DRIVER-TEST.sh
#
# Uses libfprint's own img-capture example against the freshly built library,
# so this exercises the actual driver through the public libfprint API - not
# the Python reference.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
LF="$PROJ/libfprint"
OUT="$PROJ/phase2"
DEV=spi-GXFP3200:00
BUFSIZ=65536

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"

# One frame is 17956 bytes; spidev's default 4096 bufsiz would reject it.
current=$(cat /sys/module/spidev/parameters/bufsiz 2>/dev/null || echo 0)
if [ "$current" -lt "$BUFSIZ" ]; then
	echo "== enlarging spidev buffer: $current -> $BUFSIZ =="
	echo "$DEV" >/sys/bus/spi/drivers/spidev/unbind 2>/dev/null
	modprobe -r spidev 2>/dev/null
	modprobe spidev bufsiz=$BUFSIZ
	echo spidev >"/sys/bus/spi/devices/$DEV/driver_override"
	echo "$DEV" >/sys/bus/spi/drivers/spidev/bind
fi

echo "spidev bufsiz : $(cat /sys/module/spidev/parameters/bufsiz)"
echo "spidev node   : $(ls /dev/spidev0.0 2>&1)"
echo "sysfs path    : $(readlink -f /sys/class/spidev/spidev0.0 2>/dev/null || echo '(none)')"
echo

echo "############################################################"
echo "#  1. KEEP THE SENSOR CLEAR for the first few seconds.     #"
echo "#     The driver measures its FDT baseline on the empty    #"
echo "#     platen; a finger there ruins the calibration.        #"
echo "#  2. THEN press and hold until it reports a capture.      #"
echo "############################################################"

cd "$OUT"
GOODIXSPI_DUMP_FRAME="$OUT/driver-frame-raw.bin" \
LD_LIBRARY_PATH="$LF/builddir/libfprint" \
	"$LF/builddir/examples/img-capture" "$OUT/driver-capture.pgm" 2>&1 |
	tee "$OUT/driver-test.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
echo
echo "Artifacts in $OUT"
