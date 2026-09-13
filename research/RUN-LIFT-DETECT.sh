#!/usr/bin/env bash
# Compare two candidate lift signals, since the FDT up-arm is useless.
#
#     sudo ~/Projects/fingerprint/RUN-LIFT-DETECT.sh
#
# Keep the sensor CLEAR during calibration, then press and hold. It samples
# once a second for 20 s and tells you halfway through to lift. The column
# that changes when you lift is the signal the driver should use.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase4"
[ "$(id -u)" -eq 0 ] || { echo "must run as root: sudo $0" >&2; exit 1; }
mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"
python3 -u "$PROJ/probe/lift_detect.py" 2>&1 | tee "$OUT/lift-detect.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo; echo "Saved to $OUT/lift-detect.txt"
