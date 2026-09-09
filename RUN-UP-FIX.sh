#!/usr/bin/env bash
# Test the corrected finger-up threshold transform (+0x15 offset) recovered
# from gfspi.dll 0x18000aebc. Optional polish: if it works, the driver can drop
# image polling for lift detection and use the interrupt instead.
#
#     sudo ~/Projects/fingerprint/RUN-UP-FIX.sh
#
# Keep the sensor clear during calibration, press and HOLD, then lift when told.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase4"
[ "$(id -u)" -eq 0 ] || { echo "must run as root: sudo $0" >&2; exit 1; }
mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"
python3 -u "$PROJ/probe/fdt_up_fixed.py" 2>&1 | tee "$OUT/up-fix.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo; echo "Saved to $OUT/up-fix.txt"
