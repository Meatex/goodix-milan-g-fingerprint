#!/usr/bin/env python3
"""Find a lift signal that actually tracks the finger.

The FDT up-arm is useless: it reports 0x0200 exactly ~23 ms after arming every
time, whether the finger is held or not, and reports nothing when the finger
genuinely leaves. So the driver needs a different source of truth for "finger
off". Two candidates, both built only from operations already proven on this
hardware:

  A. image contrast - capture a frame and measure max-min. A finger gives
     ~2200-2400; an empty platen should be far flatter.
  B. down-arm refusal - arming for finger-down while a finger is present is
     refused with 0x0080 (the ISR's state 0x0F). If that only happens while
     the platen is occupied, its disappearance is the lift.

This samples both, once per second, while you hold and then lift, and prints
them side by side so the one that actually transitions is obvious.
"""
import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import FRAME_LEN, IMAGE_ADDR, MODE5_TABLE, check_crc, transpose, unpack12
from fdt_calib import (
    DLCFG_TYPE2, FDT_DOWN, FDT_REGS, postprocess, read_fdt_base, reset_pulse, wake,
)

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
SAMPLES = 20
INTERVAL = 1.0


def drain(poller, int_fd):
    while poller.poll(0):
        g.read_event(int_fd)


def grab_frame(spi_fd, poller, int_fd):
    """Capture one frame; returns contrast or None."""
    for addr, value in MODE5_TABLE:
        gx.write16(spi_fd, addr, 0x0000 if addr == 0x0070 else value)
    gx.write16(spi_fd, 0x0066, 0x0200)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC2)
    time.sleep(0.001)
    gx.write16(spi_fd, 0x0054, 0x0110)

    deadline = time.time() + 1.0
    while time.time() < deadline:
        if not poller.poll(100):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        if (st & 0x07FF) == 0x0008:
            frame = gx.read(spi_fd, IMAGE_ADDR, FRAME_LEN)
            ok, _, _ = check_crc(frame)
            if not ok:
                return None
            px = transpose(unpack12(frame))
            return max(px) - min(px)
    return None


def probe_down_arm(spi_fd, poller, int_fd, thresholds):
    """Arm for finger-down and report the first status, if any."""
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)

    deadline = time.time() + 0.3
    seen = None
    while time.time() < deadline:
        if not poller.poll(50):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        seen = st & 0x07FF
        break
    return seen


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-lift-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-lift-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

    try:
        print("== bring-up ==", flush=True)
        reset_pulse(rst_fd)
        gx.write16(spi_fd, 0x0124, 0x0500)
        gx.write16(spi_fd, 0x0204, 0x0000)
        gx.write_cmd(spi_fd, 0xC0)
        time.sleep(0.010)
        raw = gx.read(spi_fd, 0x0000, 4)
        print(f"  chipid 0x{(raw[2]<<24)|(raw[3]<<16)|(raw[0]<<8)|raw[1]:08X}", flush=True)
        wake(spi_fd)
        if gx.read16(spi_fd, 0x0126) & 0x0400:
            for addr, value in DLCFG_TYPE2:
                gx.write16(spi_fd, addr, value)
        gx.write16(spi_fd, 0x0124, 0x00FF)

        print("  calibrating (KEEP SENSOR CLEAR)", flush=True)
        time.sleep(0.5)
        read_fdt_base(spi_fd)
        down_th = postprocess(read_fdt_base(spi_fd))

        print("\n  baseline sample with platen CLEAR:", flush=True)
        clear_contrast = grab_frame(spi_fd, poller, int_fd)
        clear_status = probe_down_arm(spi_fd, poller, int_fd, down_th)
        print(f"    contrast={clear_contrast}  down-arm status="
              f"{'none' if clear_status is None else f'0x{clear_status:04X}'}", flush=True)

        print(f"\n  >>> PRESS AND HOLD. Lift when it says LIFT (about halfway). <<<\n",
              flush=True)
        time.sleep(2.0)

        print(f"  {'t':>4}  {'contrast':>8}  {'down-arm':>9}   state", flush=True)
        for i in range(SAMPLES):
            if i == SAMPLES // 2:
                print("\n  >>> LIFT YOUR FINGER NOW <<<\n", flush=True)
            contrast = grab_frame(spi_fd, poller, int_fd)
            status = probe_down_arm(spi_fd, poller, int_fd, down_th)
            hint = ""
            if contrast is not None and clear_contrast is not None:
                hint = "FINGER" if contrast > clear_contrast * 1.5 else "clear?"
            print(f"  {i:>4}  {str(contrast):>8}  "
                  f"{('none' if status is None else f'0x{status:04X}'):>9}   {hint}",
                  flush=True)
            time.sleep(INTERVAL)

        print("\n== interpretation ==")
        print("  Whichever column changes at the moment you lifted is the usable")
        print("  lift signal. Contrast dropping to near the clear baseline means")
        print("  image-based detection works; the down-arm status changing from")
        print("  0x0080 to something else means arm-refusal works and is cheaper.")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
