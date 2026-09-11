#!/usr/bin/env bash
# Build the evaluation tool against the driver's own matcher module, so the
# measured accuracy is the shipping code's accuracy.
set -euo pipefail
PROJ=/home/skinny/Projects/fingerprint
D="$PROJ/libfprint/libfprint/drivers"
cc -O3 -march=native -o "$PROJ/tools/ncc_match" \
  "$PROJ/tools/ncc_match.c" "$D/goodixspi_match.c" \
  -I"$D" $(pkg-config --cflags --libs glib-2.0) -lm
echo "built $PROJ/tools/ncc_match"
