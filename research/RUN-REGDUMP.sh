#!/usr/bin/env bash
# Register dump using the protocol recovered from gfspi.dll.
# No interaction needed - do NOT touch the sensor, just run it:
#
#     sudo ~/Projects/fingerprint/RUN-REGDUMP.sh
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase0"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -rf "$PROJ/probe/__pycache__"

python3 "$PROJ/probe/reg_dump.py" 2>&1 | tee "$OUT/reg-dump.txt"

chown -R skinny:skinny "$OUT" 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
echo
echo "Saved to $OUT/reg-dump.txt"
