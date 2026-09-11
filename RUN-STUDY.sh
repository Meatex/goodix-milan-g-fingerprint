#!/usr/bin/env bash
# Enrolment-coverage and false-accept study.
#
# Two things are being measured, and only one of them has been measured
# properly so far.
#
#  1. Where the accept-rate curve flattens. At zero false accepts it has run
#     0% at one enrolled sample to roughly 50% at fifteen and was still
#     climbing when the data ran out. The vendor accumulates up to 40 samples
#     per finger, so 40 presses should show where the ceiling really is.
#
#  2. The false-accept rate. Every "zero false accepts" figure so far rests
#     on a few hundred cross-finger comparisons, which only bounds FAR to
#     under about one percent. That is nowhere near good enough to put a
#     finger in front of sudo. More fingers, and crucially fingers belonging
#     to SOMEONE ELSE, are what turn a ceiling into a measurement.
#
# Run the whole thing in one sitting: the flat-field reference is captured
# once at the start and reused, so mixing sessions would compare frames
# corrected against different references.
#
# Usage:
#   RUN-STUDY.sh enrol      # 40 presses of the finger being enrolled
#   RUN-STUDY.sh impostor <name>   # 8 presses of some other finger
#   RUN-STUDY.sh report     # score everything collected so far
#
# For the impostor pass, use several of your own fingers AND at least one
# other person's. Self-impostors understate the risk: different fingers of
# one person are more alike than fingers of different people.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase10"
mkdir -p "$OUT"
export COLLECT_OUTDIR="$OUT"

mode="${1:-report}"

case "$mode" in
  enrol)
    echo "############################################################"
    echo "#  ENROLMENT FINGER: 40 presses"
    echo "#"
    echo "#  Vary the position deliberately and systematically:"
    echo "#    10 presses centred"
    echo "#    10 rolled towards the tip"
    echo "#    10 rolled towards the base"
    echo "#    10 rolled left and right"
    echo "#  Coverage is the whole point - identical presses teach it nothing."
    echo "############################################################"
    python3 -u "$PROJ/probe/collect_prints.py" enrol 40
    ;;

  impostor)
    name="${2:-}"
    if [ -z "$name" ]; then
      echo "usage: RUN-STUDY.sh impostor <name>   e.g. 'alice-index' or 'my-thumb'"
      exit 2
    fi
    case "$name" in
      enrol|enrol-*)
        echo "Pick a name other than 'enrol': that label is the genuine finger."
        exit 2
        ;;
    esac
    echo "############################################################"
    echo "#  IMPOSTOR FINGER: $name, 8 presses"
    echo "############################################################"
    python3 -u "$PROJ/probe/collect_prints.py" "imp$name" 8
    ;;

  report)
    if [ ! -f "$OUT/base/clear.bin" ]; then
      echo "No flat-field reference in $OUT/base - run 'RUN-STUDY.sh enrol' first."
      exit 1
    fi
    n=$(ls "$OUT"/*.bin 2>/dev/null | wc -l)
    if [ "$n" -lt 4 ]; then
      echo "Only $n frames collected; nothing worth scoring yet."
      exit 1
    fi
    echo "############################################################"
    echo "#  Scoring $n frames with the driver's own matcher"
    echo "############################################################"
    "$PROJ/tools/ncc_match" --base "$OUT/base/clear.bin" "$OUT"/*.bin \
      2>&1 | tee "$OUT/study.txt"
    echo
    echo "Saved to $OUT/study.txt"
    ;;

  *)
    echo "usage: RUN-STUDY.sh [enrol | impostor <name> | report]"
    exit 2
    ;;
esac

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
