#!/usr/bin/env bash
# Finger-down/up detection with the vendor's OTP-derived configuration
# (fdtth/gain), replicated from gfspi.dll. Stops fprintd for the duration
# because the probe needs the SPI and GPIO lines to itself.
#
#     sudo ~/Projects/fingerprint/research/RUN-FDT-OTP.sh
#
# Follow the prompts: keep clear during calibration and the idle test, then
# four times: press and hold, keep holding, lift when told.
set -uo pipefail
PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase12"
[ "$(id -u)" -eq 0 ] || { echo "must run as root: sudo $0" >&2; exit 1; }
[ -e /dev/spidev0.0 ] || { echo "/dev/spidev0.0 missing: install the fixed package first" >&2; exit 1; }
mkdir -p "$OUT"
systemctl stop fprintd 2>/dev/null
rm -rf "$PROJ/probe/__pycache__"
python3 -u "$PROJ/probe/fdt_otp.py" 2>&1 | tee "$OUT/fdt-otp.txt"
rm -rf "$PROJ/probe/__pycache__"
chown -R skinny:skinny "$OUT" 2>/dev/null
echo; echo "Saved to $OUT/fdt-otp.txt"
