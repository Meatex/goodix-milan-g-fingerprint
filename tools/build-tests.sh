#!/usr/bin/env bash
# Build and run the driver's unit tests. These link the driver's own modules,
# never a copy of them.
set -euo pipefail
PROJ=/home/skinny/Projects/fingerprint
D="$PROJ/libfprint/libfprint/drivers"
cc -O2 -g -o /tmp/test_template_io "$PROJ/tools/test_template_io.c" \
  "$D/goodixspi_match.c" -I"$D" $(pkg-config --cflags --libs glib-2.0) -lm
/tmp/test_template_io

# OTP and finger-detect arithmetic, pinned to tables verified on hardware.
cc -O2 -g -Wall -o /tmp/test_fdt "$PROJ/tools/test_fdt.c" \
  "$D/goodixspi_fdt.c" -I"$D" $(pkg-config --cflags --libs glib-2.0)
/tmp/test_fdt

# Device construction. A malformed driver class aborts fprintd at startup for
# every reader on the machine, so this must run before any install.
cc -O1 -o /tmp/test_enumerate "$PROJ/tools/test_enumerate.c" \
  $(pkg-config --cflags glib-2.0 gio-2.0) \
  -I"$PROJ/libfprint/libfprint" -I"$PROJ/libfprint/builddir/libfprint" \
  -I"$PROJ/libfprint" "$PROJ/libfprint/builddir/libfprint/libfprint-2.so.2" \
  $(pkg-config --libs glib-2.0 gobject-2.0 gio-2.0) \
  -Wl,-rpath,"$PROJ/libfprint/builddir/libfprint"
/tmp/test_enumerate
