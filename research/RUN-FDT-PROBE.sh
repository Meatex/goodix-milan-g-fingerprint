#!/usr/bin/env bash
# Diagnose why FDT finger-detection never signals.
#
#     sudo ~/Projects/fingerprint/RUN-FDT-PROBE.sh
#
# Touch and release the sensor repeatedly during the 20 second watch window.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase2"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

python3 -u "$PROJ/probe/fdt_probe.py" 2>&1 | tee "$OUT/fdt-probe.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/fdt-probe.txt"
