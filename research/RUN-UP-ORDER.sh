#!/usr/bin/env bash
# Determine the correct finger-up threshold word layout.
#
# Press and hold when told, and DO NOT LIFT until the script says to.
# Four candidate layouts are tried while you hold; the silent one is then
# tested against a real lift.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase4"
mkdir -p "$OUT"
python3 -u "$PROJ/probe/fdt_up_order.py" 2>&1 | tee "$OUT/up-order.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/up-order.txt"
