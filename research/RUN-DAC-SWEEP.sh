#!/usr/bin/env bash
# Sweep the analogue DAC (0x0220) and measure ridge modulation per setting.
#
# Press and hold when told, and KEEP STILL until the sweep finishes - each
# setting captures one frame, and movement between them would be
# indistinguishable from a gain change.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase5"
mkdir -p "$OUT"
python3 -u "$PROJ/probe/dac_sweep.py" 2>&1 | tee "$OUT/dac-sweep.txt"
echo
echo "== minutiae per DAC setting (this is the number that matters) =="
"$PROJ/tools/img_match" "$OUT"/dac-*.bin 2>&1 | tee -a "$OUT/dac-sweep.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/dac-sweep.txt"
