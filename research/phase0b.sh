#!/usr/bin/env bash
# Phase 0b: verify the GPIO mapping decoded from the DSDT and check whether
# the sensor drives MISO at all.
#   INT  = gpiochip0 line 88  (GPP_D16, GpioInt Edge ActiveHigh)
#   RST  = gpiochip0 line 130 (GPP_F10, GpioIo OutputOnly)
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase0"
mkdir -p "$OUT"

if ! command -v gpioinfo >/dev/null; then
	echo "== installing libgpiod =="
	pacman -S --needed --noconfirm libgpiod
fi

echo "== gpiochip0 summary =="
gpioinfo gpiochip0 2>/dev/null | head -3

echo "== candidate lines =="
gpioinfo gpiochip0 2>/dev/null | grep -E "^\s*(line\s+)?(88|130)\b|gpiochip0 (88|130)" | tee "$OUT/gpio-lines.txt"

echo
echo "== SPI liveness probe =="
python3 "$PROJ/probe/spi_liveness.py" /dev/spidev0.0 2>&1 | tee "$OUT/spi-liveness.txt"

chown -R skinny:skinny "$OUT"
echo "== done =="
