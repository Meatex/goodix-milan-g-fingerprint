#!/usr/bin/env bash
# Characterise FDT behaviour before changing the driver again.
#
#     sudo ~/Projects/fingerprint/RUN-FDT-BEHAVIOUR.sh hold
#     sudo ~/Projects/fingerprint/RUN-FDT-BEHAVIOUR.sh taps
#
# hold: press and HOLD without lifting for 20 s. Every event is logged; any
#       0x0200 during the hold is a spurious "lift" and proves the driver
#       cannot trust that status on its own.
# taps: eight press/lift cycles, measuring how long after arming each genuine
#       event actually arrives. That distribution decides the settle window.
#
# Keep the sensor CLEAR during calibration in both modes.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase4"
MODE="${1:-hold}"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0 [hold|taps]" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

python3 -u "$PROJ/probe/fdt_behaviour.py" "$MODE" 2>&1 | tee "$OUT/fdt-$MODE.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/fdt-$MODE.txt"
