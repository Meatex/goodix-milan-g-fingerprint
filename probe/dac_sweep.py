#!/usr/bin/env python3
"""Sweep the analogue DAC (register 0x0220) and measure image quality.

Why
---
Our captured frames are recognisably fingerprints but soft: NBIS extracts only
3 minutiae from one, where bozorth3 needs roughly twenty to reach the driver's
match threshold of 24.  That is the whole reason fprintd-verify never matches -
not geometry, not polarity, and not the 12-to-8-bit reduction (stretching the
frame to the full byte range was measured and changed nothing).

The vendor does something before every single capture that we never do.  From
docs/init-sequence.md section 7, the WBF service's capture action is:

    action 9 -> set_dac(0); ops->capture()          ; 18000c9af / 18000c9ba

and set_dac (0x18000c2cc, mode 0) is:

    write16(0x0220, dac_base - (delta << 4))
    dac_base = read16(0x0220)          ; sampled by Milan_GetDacVal, 18000b73e
    delta    = 0x200 / read16(0x005C)  ; 18000b7a0

0x0220 is the AFE's operating point.  Left at its power-on value the pixels sit
wherever they land - on this unit mean 1666 of 4095, with the 2nd/98th
percentiles at 0/2036 - and ridge modulation is only a small part of that.
Moving the DAC shifts the whole sensor into or out of its linear region.

Rather than trust the vendor's single formula, sweep the register and measure.
For each setting this captures a frame while you hold still and reports the
ridge modulation, so the best value is chosen from evidence.  Frames are saved
so tools/img_match can then count real minutiae per setting.

Usage:  press and hold when told, and keep still for the whole sweep.
"""

import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import (
    FRAME_LEN, IMAGE_ADDR, MODE5_TABLE, capture_once, check_crc,
    device_enable, transpose, unpack12, wake,
)
from fdt_calib import DLCFG_TYPE2, FDT_DOWN, FDT_REGS, postprocess, read_fdt_base

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130

DAC_REG = 0x0220
GAIN_REG = 0x005C
OUTDIR = "/home/skinny/Projects/fingerprint/phase5"

# The vendor's own step is (0x200 / gain) << 4; with the mode-5 table's
# 0x005C = 0x0100 that is 0x20. Sweep well past it in both directions so we
# can see the shape of the response rather than just one point.
SWEEP_STEP = 0x20
SWEEP_SPAN = 6          # steps either side of the power-on value


def frame_stats(frame):
    """Ridge modulation, robust to the handful of dead and saturated pixels."""
    px = transpose(unpack12(frame))
    s = sorted(px)
    n = len(s)
    p2, p50, p98 = s[int(n * 0.02)], s[n // 2], s[int(n * 0.98)]
    spread = p98 - p2

    # Local modulation: mean absolute difference between horizontally adjacent
    # pixels. Ridge contrast lives here; a soft image has a large spread but
    # small neighbour differences, which is exactly what mindtct chokes on.
    w = 176
    acc = 0
    cnt = 0
    for row in range(len(px) // w):
        base = row * w
        for i in range(base, base + w - 1):
            acc += abs(px[i] - px[i + 1])
            cnt += 1
    return spread, p50, acc / cnt if cnt else 0.0


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-dac-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-dac-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

    try:
        print("== bring-up ==", flush=True)
        device_enable(spi_fd, rst_fd)
        wake(spi_fd)
        if gx.read16(spi_fd, 0x0126) & 0x0400:
            for addr, value in DLCFG_TYPE2:
                gx.write16(spi_fd, addr, value)
        gx.write16(spi_fd, 0x0124, 0x00FF)

        for addr, value in MODE5_TABLE:
            gx.write16(spi_fd, addr, value)

        dac_base = gx.read16(spi_fd, DAC_REG)
        gain = gx.read16(spi_fd, GAIN_REG)
        vendor_delta = (0x200 // gain) << 4 if gain else 0
        print(f"  0x0220 (DAC) power-on = 0x{dac_base:04X}", flush=True)
        print(f"  0x005C (gain)         = 0x{gain:04X}", flush=True)
        print(f"  vendor set_dac(0) would write 0x{dac_base - vendor_delta:04X}"
              f"  (base - 0x{vendor_delta:02X})", flush=True)

        print("\n  >>> PRESS AND HOLD, AND KEEP STILL FOR THE WHOLE SWEEP <<<\n",
              flush=True)
        time.sleep(3.0)

        values = [dac_base + k * SWEEP_STEP
                  for k in range(-SWEEP_SPAN, SWEEP_SPAN + 1)]
        results = []

        print(f"  {'DAC':>6}  {'spread':>7}  {'median':>7}  {'modulation':>10}",
              flush=True)
        for v in values:
            if not 0 <= v <= 0xFFFF:
                continue
            gx.write16(spi_fd, DAC_REG, v)
            time.sleep(0.05)
            frame = capture_once(spi_fd, int_fd, scramble=False)
            # capture_once reprograms the mode-5 table; confirm that did not
            # take the DAC with it, rather than assuming the setting held.
            back = gx.read16(spi_fd, DAC_REG)
            if back != v:
                print(f"  0x{v:04X}   clobbered by the capture table -> 0x{back:04X}",
                      flush=True)
                continue
            if frame is None or not check_crc(frame):
                print(f"  0x{v:04X}   capture failed / bad CRC", flush=True)
                continue
            spread, median, modulation = frame_stats(frame)
            path = os.path.join(OUTDIR, f"dac-{v:04X}.bin")
            with open(path, "wb") as fh:
                fh.write(frame)
            results.append((modulation, v, spread, median))
            print(f"  0x{v:04X}  {spread:7d}  {median:7d}  {modulation:10.1f}",
                  flush=True)

        gx.write16(spi_fd, DAC_REG, dac_base)

        if not results:
            print("\n  No frames captured - is the finger on the sensor?")
            return

        results.sort(reverse=True)
        best_mod, best_v, best_spread, _ = results[0]
        baseline = [r for r in results if r[1] == dac_base]
        print("\n== verdict ==")
        print(f"  best modulation {best_mod:.1f} at DAC 0x{best_v:04X} "
              f"(spread {best_spread})")
        if baseline:
            b = baseline[0][0]
            print(f"  power-on DAC 0x{dac_base:04X} gives {b:.1f} "
                  f"-> {best_mod / b:.2f}x improvement available"
                  if b else "  power-on DAC gives no modulation at all")
        print(f"\n  Frames saved in {OUTDIR}. Count real minutiae with:")
        print(f"    tools/img_match {OUTDIR}/dac-*.bin")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
