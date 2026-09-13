#!/usr/bin/env bash
# Calibrate FDT thresholds from a measured baseline, then test finger detection.
#
#     sudo ~/Projects/fingerprint/RUN-FDT-CALIB.sh
#
# IMPORTANT: keep the sensor CLEAR (nothing touching it) until you see
# "TOUCH AND RELEASE". The baseline is a measurement of the empty platen; if
# your finger is on it during calibration the thresholds will be garbage.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase2"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

python3 -u "$PROJ/probe/fdt_calib.py" 2>&1 | tee "$OUT/fdt-calib.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/fdt-calib.txt"
