#!/usr/bin/env bash
# Build the offline matcher against the libfprint tree we already build the
# driver from, so the NBIS code and thresholds are identical to the shipped one.
set -euo pipefail
PROJ=/home/skinny/Projects/fingerprint
LF="$PROJ/libfprint"
cc -O2 -o "$PROJ/tools/img_match" "$PROJ/tools/img_match.c" \
  -I"$LF/libfprint" -I"$LF/libfprint/nbis/include" -I"$LF/libfprint/nbis/libfprint-include" -I"$LF" -I"$LF/builddir" -I"$LF/builddir/libfprint" \
  $(pkg-config --cflags glib-2.0 gio-2.0 gusb) \
  -Wl,--start-group "$LF"/builddir/libfprint/libfprint-private.a "$LF"/builddir/libfprint/libfprint-drivers.a "$LF"/builddir/libfprint/libnbis.a "$LF"/builddir/libfprint/libfprint-2.so.2 -Wl,--end-group \
  $(pkg-config --libs glib-2.0 gobject-2.0 gio-2.0 gmodule-2.0 gusb libusb-1.0 gudev-1.0 pixman-1 nss openssl) -lm \
  -Wl,-rpath,"$LF/builddir/libfprint"
echo "built $PROJ/tools/img_match"
