#!/usr/bin/env bash
# Settle whether disabling the on-chip scrambler costs us image quality.
# Press and hold, and keep still: two captures are taken back to back.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase8"
mkdir -p "$OUT"
python3 -u "$PROJ/probe/scrambler_test.py" 2>&1 | tee "$OUT/scrambler.txt"
chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/scrambler.txt"
