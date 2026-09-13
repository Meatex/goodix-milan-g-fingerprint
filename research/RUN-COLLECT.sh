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
# Every configuration worth judging, on identical data. The question is not
# "does the same finger match itself" - it is whether genuine and impostor
# scores separate at all.
: > "$OUT/separation.txt"
for cfg in "highpass 264x264 averaged" "stretch 176x54 averaged" \
           "highpass 264x264 single" "stretch 176x54 single"; do
  set -- $cfg
  map=$1; geom=$2; set_name=$3
  src="$OUT"
  [ "$set_name" = single ] && src="$OUT/single"
  echo | tee -a "$OUT/separation.txt"
  echo "===== map=$map geometry=$geom frames=$set_name =====" \
    | tee -a "$OUT/separation.txt"
  "$PROJ/tools/img_match" --map "$map" --out "$geom" "$src"/*.bin 2>&1 \
    | sed -n '/genuine vs impostor/,$p' | tee -a "$OUT/separation.txt"
done

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/separation.txt"
