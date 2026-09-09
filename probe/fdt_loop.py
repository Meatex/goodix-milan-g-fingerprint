#!/usr/bin/env python3
"""The complete driver loop in Python: calibrate, then detect-capture-release.

Finger detection is confirmed working once the FDT thresholds are calibrated
from a measured baseline. FDT is one-shot, so each event needs a fresh arm.
This proves the whole cycle end to end and saves an image per touch, which is
exactly the sequence the C driver has to reproduce:

    calibrate once
    loop:
        arm finger-down (cmd 0xC1), wait for 0x0002, ack
        capture a frame
        arm finger-up   (cmd 0xC1), wait for 0x0200, ack
"""
import os
import select
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import (
    DLCFG_TYPE2, MODE5_TABLE, FRAME_LEN, IMAGE_ADDR,
    check_crc, transpose, unpack12, write_png,
)
from fdt_calib import (
    BASE_READ_CFG, FDT_DOWN, FDT_REGS, STATUS_NAMES,
    postprocess, read_fdt_base, reset_pulse, wake,
)

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
OUTDIR = "/home/skinny/Projects/fingerprint/phase2/loop"
CYCLES = 3

FDT_UP = [
    (0x00BA, 0x8001), (0x012A, 0x0200), (0x0022, 0x2001), (0x0024, 0x0014),
    (0x0080, 0x0003), (0x005C, 0x0100), (0x0056, 0x2A02), (0x0058, 0x0005),
    (0x0066, 0x0200), (0x0082, 0x1380), (0x007C, 0x4401), (0x0020, 0x4010),
]


def drain(poller, int_fd):
    while poller.poll(0):
        g.read_event(int_fd)


def arm(spi_fd, poller, int_fd, table, thresholds):
    for addr, value in table:
        gx.write16(spi_fd, addr, value)
    # The arm tables do not touch 0x0084..0x009A, but re-assert the calibrated
    # thresholds anyway so a stray DlCfg can never leave factory values behind.
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)


def wait_status(spi_fd, poller, int_fd, want, timeout_s, settle_s=0.0,
                rearm=None):
    """Wait for a specific 0x0126 cause, acking everything as the ISR does.

    Programming the threshold registers and arm tables generates edges of its
    own, and they land after the pre-arm drain, so the first event after an
    arm is usually an artifact rather than a finger. Anything arriving inside
    settle_s is treated as stale: ack it and, because FDT is one-shot, re-arm
    before waiting again. A real press or lift is always far slower than this.
    """
    deadline = time.time() + timeout_s
    armed_at = time.time()
    stale = 0
    while time.time() < deadline:
        if not poller.poll(200):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        masked = st & 0x07FF
        age = time.time() - armed_at
        if masked == want and age < settle_s:
            stale += 1
            if rearm is not None:
                rearm()
            armed_at = time.time()
            continue
        if masked == want:
            if stale:
                print(f"      (discarded {stale} stale event(s) within "
                      f"{settle_s * 1000:.0f} ms of arming)", flush=True)
            return masked
        if masked:
            print(f"      (ignored 0x{masked:04X} {STATUS_NAMES.get(masked,'unknown')})", flush=True)
            if rearm is not None:
                rearm()
                armed_at = time.time()
    return None


def capture(spi_fd, poller, int_fd):
    for addr, value in MODE5_TABLE:
        gx.write16(spi_fd, addr, 0x0000 if addr == 0x0070 else value)
    gx.write16(spi_fd, 0x0066, 0x0200)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC2)
    time.sleep(0.001)
    gx.write16(spi_fd, 0x0054, 0x0110)
    if wait_status(spi_fd, poller, int_fd, 0x0008, 2.0) is None:
        return None
    return gx.read(spi_fd, IMAGE_ADDR, FRAME_LEN)


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-loop-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-loop-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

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

    print("== calibrate (KEEP SENSOR CLEAR) ==", flush=True)
    time.sleep(0.5)
    read_fdt_base(spi_fd)
    thresholds = postprocess(read_fdt_base(spi_fd))
    print("  thresholds: " + " ".join(f"{t:04X}" for t in thresholds), flush=True)

    ok = 0
    for cycle in range(1, CYCLES + 1):
        print(f"\n== cycle {cycle}/{CYCLES}: TOUCH THE SENSOR ==", flush=True)
        arm_down = lambda: arm(spi_fd, poller, int_fd, FDT_DOWN, thresholds)
        arm_down()
        if wait_status(spi_fd, poller, int_fd, 0x0002, 30.0,
                       settle_s=0.25, rearm=arm_down) is None:
            print("  no finger-down within 30 s", flush=True)
            break
        print("  finger DOWN", flush=True)

        frame = capture(spi_fd, poller, int_fd)
        if frame is None:
            print("  capture timed out", flush=True)
        else:
            crc_ok, _, _ = check_crc(frame)
            pixels = transpose(unpack12(frame))
            lo, hi = min(pixels), max(pixels)
            mean = sum(pixels) / len(pixels)
            print(f"  captured: CRC {'OK' if crc_ok else 'BAD'}, "
                  f"min {lo} max {hi} mean {mean:.0f}", flush=True)
            with open(f"{OUTDIR}/cycle{cycle}-raw.bin", "wb") as fh:
                fh.write(frame)
            write_png(f"{OUTDIR}/cycle{cycle}.png", pixels, 176, 54)
            if crc_ok and hi > lo:
                ok += 1

        # The up thresholds must come from a baseline measured with the finger
        # STILL ON the platen (Milan_GetFdtUpReg), not the clear-platen set
        # used for finger-down. Arming up with the down set leaves the
        # comparator already deviated, so no lift event can ever fire -- which
        # is also what produces the 0x0080 "condition already true" storm.
        up_base = read_fdt_base(spi_fd)
        up_thresholds = postprocess(up_base)
        print("  up thresholds (finger present): "
              + " ".join(f"{t:04X}" for t in up_thresholds), flush=True)

        print("  now LIFT your finger", flush=True)
        arm_up = lambda: arm(spi_fd, poller, int_fd, FDT_UP, up_thresholds)
        arm_up()
        if wait_status(spi_fd, poller, int_fd, 0x0200, 30.0,
                       settle_s=0.25, rearm=arm_up) is None:
            print("  no finger-up within 30 s (continuing)", flush=True)
        else:
            print("  finger UP", flush=True)

        # Back to the clear-platen set before arming down again.
        for reg, value in zip(FDT_REGS, thresholds):
            gx.write16(spi_fd, reg, value)

    print(f"\n== {ok}/{CYCLES} cycles produced a valid image ==")
    print(f"   images in {OUTDIR}")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
