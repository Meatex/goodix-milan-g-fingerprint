#!/usr/bin/env python3
"""Collect labelled frames from several fingers, for security measurement.

Why
---
Verification currently accepts the wrong finger.  Every measurement taken so
far only asked whether two frames of the SAME finger match - which cannot
detect a matcher that accepts anything with ridges on it.  What was never
measured is the impostor distribution: how a frame of one finger scores
against a frame of a different one.

Without that, no threshold can be justified and no claim about security means
anything.  This collects several frames per finger, labelled, so
tools/img_match can report both distributions and say whether they overlap.

Usage:
    collect_prints.py <label> [count]

Run it once per finger with a distinct label, e.g.

    collect_prints.py right-index 6
    collect_prints.py right-middle 6
    collect_prints.py left-index 6

then:

    tools/img_match --map highpass --out 264x264 phase6/*.bin

Frames are named <label>-<n>.bin, which is the labelling img_match expects.
"""

import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import (
    capture_once, check_crc, device_enable, transpose, unpack12, wake,
)
from fdt_calib import (
    DLCFG_TYPE2, FDT_DOWN, FDT_REGS, postprocess, read_fdt_base,
)

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
OUTDIR = "/home/skinny/Projects/fingerprint/phase6"

LIFT_FLOOR_PCT = 103      # same rule the driver uses
LIFT_POLL_S = 0.12
LIFT_MAX_POLLS = 60


def drain(poller, int_fd):
    while poller.poll(0):
        g.read_event(int_fd)


def frame_spread(frame):
    """5-95 percentile spread, the driver's presence metric."""
    px = transpose(unpack12(frame))
    s = sorted(px)
    n = len(s)
    return s[n - n // 20] - s[n // 20]


def arm_down(spi_fd, poller, int_fd, thresholds):
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)


def wait_press(spi_fd, poller, int_fd, timeout_s=30):
    deadline = time.time() + timeout_s
    armed_at = time.time()
    while time.time() < deadline:
        if not poller.poll(200):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        # Arming produces its own event ~24 ms later that looks exactly like a
        # press; anything that early is that artifact, not a finger.
        if (st & 0x07FF) == 0x0002 and time.time() - armed_at > 0.1:
            return True
    return False


def wait_lift(spi_fd, int_fd, floor):
    """Image-based, same approach as the driver: poll until the frame's
    spread falls back to the clear-platen floor."""
    for _ in range(LIFT_MAX_POLLS):
        time.sleep(LIFT_POLL_S)
        frame = capture_once(spi_fd, int_fd, scramble=False)
        if frame is None or not check_crc(frame):
            continue
        spread = frame_spread(frame)
        if spread <= floor * LIFT_FLOOR_PCT // 100:
            return True
    return False


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    label = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 6

    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-collect-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-collect-int",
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

        print("  calibrating (KEEP SENSOR CLEAR)", flush=True)
        time.sleep(0.5)
        read_fdt_base(spi_fd)
        thresholds = postprocess(read_fdt_base(spi_fd))

        # Clear-platen reference for lift detection.
        clear = capture_once(spi_fd, int_fd, scramble=False)
        floor = frame_spread(clear) if clear and check_crc(clear) else 600
        print(f"  clear-platen spread {floor}", flush=True)

        print(f"\n  Collecting {count} frames for '{label}'.", flush=True)
        print("  Press firmly, and vary the position slightly each time -\n"
              "  that is what real enrolment sees.\n", flush=True)

        taken = 0
        while taken < count:
            arm_down(spi_fd, poller, int_fd, thresholds)
            print(f"  [{taken + 1}/{count}] press now...", end="", flush=True)
            if not wait_press(spi_fd, poller, int_fd):
                print(" no press seen, retrying", flush=True)
                continue

            frame = capture_once(spi_fd, int_fd, scramble=False)
            if frame is None or not check_crc(frame):
                print(" bad frame, retrying", flush=True)
                continue

            spread = frame_spread(frame)
            if spread <= floor * LIFT_FLOOR_PCT // 100:
                print(f" too light (spread {spread} vs floor {floor}), retrying",
                      flush=True)
                continue

            taken += 1
            path = os.path.join(OUTDIR, f"{label}-{taken}.bin")
            with open(path, "wb") as fh:
                fh.write(frame)
            print(f" captured (spread {spread}) -> {os.path.basename(path)}",
                  flush=True)

            print("      lift...", end="", flush=True)
            print(" ok" if wait_lift(spi_fd, int_fd, floor) else " (timed out)",
                  flush=True)

        print(f"\n  Done. {taken} frames in {OUTDIR}", flush=True)
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
