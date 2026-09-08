#!/usr/bin/env bash
# Phase 0d: find out why MISO reads 0x00 although the sensor is demonstrably
# alive. Fully non-interactive - no need to touch the sensor.
#
# Established so far:
#   gpiochip0 line 130 (GPP_F10) = reset   - gates the sensor
#   gpiochip0 line  88 (GPP_D16) = interrupt - 50 Hz free-run once released
#   /dev/spidev0.0 = mode 0, 4.8 MHz, CS0, from ACPI _CRS
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase0"
mkdir -p "$OUT"

PINS=/sys/kernel/debug/pinctrl/INT344B:00/pins

echo "== GSPI0 pad mux (SPT-LP pins 39-42 = CS/CLK/MISO/MOSI) =="
if [ -r "$PINS" ]; then
	cp "$PINS" "$OUT/pinctrl-pins.txt"
	grep -E "^pin (39|40|41|42|88|130) " "$PINS" | tee "$OUT/pinmux-relevant.txt"
else
	echo "cannot read $PINS (is debugfs mounted?)" | tee "$OUT/pinmux-relevant.txt"
fi

echo
echo "== SPI controller =="
ls -l /sys/class/spi_master/ | tee "$OUT/spi-master.txt"

echo
echo "== sweep =="
python3 "$PROJ/probe/spi_sweep.py" 2>&1 | tee "$OUT/spi-sweep.txt"

chown -R skinny:skinny "$OUT"
echo
echo "== artifacts written to $OUT =="
