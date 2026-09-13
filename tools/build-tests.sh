#!/usr/bin/env bash
# Build and run the driver's unit tests. These link the driver's own modules,
# never a copy of them.
set -euo pipefail
PROJ=/home/skinny/Projects/fingerprint
D="$PROJ/libfprint/libfprint/drivers"
cc -O2 -g -o /tmp/test_template_io "$PROJ/tools/test_template_io.c" \
  "$D/goodixspi_match.c" -I"$D" $(pkg-config --cflags --libs glib-2.0) -lm
/tmp/test_template_io
