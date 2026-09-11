#!/usr/bin/env bash
# Does coverage fix it?
#
# Within one finger, pair correlations run 0.093 to 0.606: two presses of the
# same finger often sample different patches of skin, so most pairs share
# little area. That is what caps accuracy, not the matcher's search.
#
# The vendor's answer is enrolment merging - EngineAdapter.dll accumulates up
# to nMaxTemp=40 samples per finger (docs/engine-adapter.md). This measures
# whether that is also the answer for us: enrol many presses of ONE finger,
# keep the other fingers as impostors, and see how the zero-false-accept
# accept rate grows with gallery size.
#
# Press MANY times, deliberately varying position: tip, base, left, right.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase9"
mkdir -p "$OUT"
rm -f "$OUT"/*.bin "$OUT"/single/*.bin 2>/dev/null

export COLLECT_OUTDIR="$OUT"
echo "############################################################"
echo "#  Main finger: 25 presses. VARY THE POSITION each time."
echo "############################################################"
python3 -u "$PROJ/probe/collect_prints.py" right-index 25 || exit 1

for finger in right-middle left-index; do
  echo
  echo "############################################################"
  echo "#  Impostor finger: $finger, 6 presses"
  echo "############################################################"
  python3 -u "$PROJ/probe/collect_prints.py" "$finger" 6 || exit 1
done

echo
echo "############################################################"
echo "#  Accept rate versus enrolment size"
echo "############################################################"
"$PROJ/tools/ncc_match" --base "$OUT/base/clear.bin" "$OUT"/*.bin 2>&1 \
  | tee "$OUT/coverage.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/coverage.txt"
