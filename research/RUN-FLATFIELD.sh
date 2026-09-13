#!/usr/bin/env bash
# Collect a flat-field reference and labelled frames, then measure whether
# per-pixel calibration - the step the vendor's engine performs and we do not
# - makes the images separable.
#
# Sequence: keep the sensor CLEAR when told, then press when prompted.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase7"
mkdir -p "$OUT"
rm -f "$OUT"/*.bin "$OUT"/single/*.bin "$OUT"/base/*.bin 2>/dev/null

export COLLECT_OUTDIR="$OUT"
for finger in right-index right-middle left-index; do
  echo
  echo "############################################################"
  echo "#  Now using: $finger"
  echo "############################################################"
  python3 -u "$PROJ/probe/collect_prints.py" "$finger" 6 || exit 1
done

BASE="$OUT/base/clear.bin"
echo
echo "############################################################"
echo "#  NBIS, with and without per-pixel flat-field correction"
echo "############################################################"
{
  echo "--- no correction, native geometry ---"
  "$PROJ/tools/img_match" --map stretch --out 176x54 "$OUT"/*.bin | sed -n '/genuine vs/,$p'
  if [ -f "$BASE" ]; then
    echo "--- flat-field corrected, native geometry ---"
    "$PROJ/tools/img_match" --map base --base "$BASE" --out 176x54 "$OUT"/*.bin | sed -n '/genuine vs/,$p'
    echo "--- flat-field corrected, isotropic 2x (egis0570/aes3500 precedent) ---"
    "$PROJ/tools/img_match" --map base --base "$BASE" --out 352x108 "$OUT"/*.bin | sed -n '/genuine vs/,$p'
  fi
} 2>&1 | tee "$OUT/flatfield.txt"

echo
echo "############################################################"
echo "#  Correlation matcher, with and without the reference"
echo "############################################################"
{
  echo "--- estimated fixed pattern (mean of presses) ---"
  "$PROJ/tools/ncc_match" "$OUT"/*.bin | tail -5
  if [ -f "$BASE" ]; then
    echo "--- measured flat-field reference ---"
    "$PROJ/tools/ncc_match" --base "$BASE" "$OUT"/*.bin | tail -5
  fi
} 2>&1 | tee -a "$OUT/flatfield.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/flatfield.txt"
