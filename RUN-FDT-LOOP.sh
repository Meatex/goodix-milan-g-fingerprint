#!/usr/bin/env bash
# Full detect -> capture -> release loop, 3 cycles.
#
#     sudo ~/Projects/fingerprint/RUN-FDT-LOOP.sh
#
# Keep the sensor CLEAR during calibration, then follow the prompts:
# touch when it says TOUCH, lift when it says LIFT. Three times.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase2"
[ "$(id -u)" -eq 0 ] || { echo "must run as root: sudo $0" >&2; exit 1; }
mkdir -p "$OUT/loop"
rm -rf "$PROJ/probe/__pycache__"
python3 -u "$PROJ/probe/fdt_loop.py" 2>&1 | tee "$OUT/fdt-loop.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo; echo "Saved to $OUT/fdt-loop.txt, images in $OUT/loop"
