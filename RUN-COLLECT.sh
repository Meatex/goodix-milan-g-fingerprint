#!/usr/bin/env bash
# Collect labelled frames from three different fingers, then measure the
# genuine and impostor score distributions.
#
# This is the security measurement that was never made: matching the same
# finger against itself cannot reveal a matcher that accepts any finger.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase6"
mkdir -p "$OUT"
rm -f "$OUT"/*.bin

for finger in right-index right-middle left-index; do
  echo
  echo "############################################################"
  echo "#  Now using: $finger"
  echo "############################################################"
  python3 -u "$PROJ/probe/collect_prints.py" "$finger" 6 || exit 1
done

echo
echo "############################################################"
echo "#  Genuine vs impostor"
echo "############################################################"
"$PROJ/tools/img_match" --map highpass --out 264x264 "$OUT"/*.bin \
  2>&1 | tee "$OUT/separation.txt"

echo
echo "== the same frames at native geometry, for comparison =="
"$PROJ/tools/img_match" --map stretch --out 176x54 "$OUT"/*.bin \
  2>&1 | tail -12 | tee -a "$OUT/separation.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/separation.txt"
