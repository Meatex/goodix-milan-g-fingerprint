#!/usr/bin/env bash
# Read the chip's OTP calibration, then sweep the gain register 0x005C.
#
# Press and hold when told and KEEP STILL: each gain setting captures one
# frame, and finger movement between them would look exactly like a gain
# change.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase5"
mkdir -p "$OUT"
rm -f "$OUT"/gain-*.bin
python3 -u "$PROJ/probe/otp_gain.py" 2>&1 | tee "$OUT/otp-gain.txt"
echo
echo "== minutiae per gain setting (the number that decides this) =="
"$PROJ/tools/img_match" "$OUT"/gain-*.bin 2>&1 | tee -a "$OUT/otp-gain.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/otp-gain.txt"
