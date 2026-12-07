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
# Usage (as root for enrol/impostor: they drive the sensor directly):
#   sudo RUN-STUDY.sh enrol             # 40 presses of the finger being enrolled
#   sudo RUN-STUDY.sh impostor <name>   # 8 presses of some other finger
#   RUN-STUDY.sh report                 # score everything collected so far
#
# For the impostor pass, use several of your own fingers AND at least one
# other person's. Self-impostors understate the risk: different fingers of
# one person are more alike than fingers of different people.
#
# Frames are captured at the OTP gain, as the driver does. phase10/ holds the
# earlier study at gain 0x0080 and must not be mixed in; this one is phase13/.
#
# Prefix any command with "ab" for the paired gain comparison: every press is
# captured at gain 0x0080 and at the OTP gain back to back, into
# phase14/g0080 and phase14/g00E0, and the report scores each set on its own.
# Same presses, same placement - only the gain differs.
#   sudo RUN-STUDY.sh ab enrol | sudo RUN-STUDY.sh ab impostor <name> | RUN-STUDY.sh ab report
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase13"
ARGS="$*"
if [ "${1:-}" = ab ]; then
  shift
  OUT="$PROJ/phase14"
  export COLLECT_GAINS="0x0080,otp"
fi
mkdir -p "$OUT"
export COLLECT_OUTDIR="$OUT"

mode="${1:-report}"
# Both spellings: "imposter" is the common one, and a typo here only printed
# the usage line.
[ "$mode" = imposter ] && mode=impostor

if [ "$mode" = enrol ] || [ "$mode" = impostor ]; then
  [ "$(id -u)" -eq 0 ] || { echo "must run as root: sudo $0 $ARGS" >&2; exit 1; }
  # The probe needs the SPI and GPIO lines to itself.
  systemctl stop fprintd 2>/dev/null
fi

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
    # One set per directory holding a reference: OUT itself, or one per gain.
    found=0
    for dir in "$OUT" "$OUT"/g*; do
      [ -f "$dir/base/clear.bin" ] || continue
      found=1
      n=$(ls "$dir"/*.bin 2>/dev/null | wc -l)
      if [ "$n" -lt 4 ]; then
        echo "Only $n frames in $dir; nothing worth scoring yet."
        continue
      fi
      echo "############################################################"
      echo "#  $dir: gain $(cat "$dir/gain.txt" 2>/dev/null || echo unknown)"
      echo "#  Scoring $n frames with the driver's own matcher"
      echo "############################################################"
      "$PROJ/tools/ncc_match" --base "$dir/base/clear.bin" "$dir"/*.bin \
        2>&1 | tee "$dir/study.txt"
      echo
      echo "Saved to $dir/study.txt"
      echo
    done
    if [ "$found" -eq 0 ]; then
      echo "No flat-field reference under $OUT - run the enrol step first."
      exit 1
    fi
    ;;

  *)
    echo "usage: RUN-STUDY.sh [enrol | impostor <name> | report]"
    exit 2
    ;;
esac

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
