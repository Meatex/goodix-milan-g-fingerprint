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
            return frame_stats(px)
    return None


def frame_stats(px):
    """max-min saturates on stray pixels in both states, so also report
    robust measures: the 5-95 percentile spread, the mean, and the standard
    deviation. Ridges give structure a flat platen does not."""
    s = sorted(px)
    n = len(s)
    mean = sum(px) / n
    var = sum((p - mean) ** 2 for p in px) / n
    return {
        "contrast": s[-1] - s[0],
        "spread": s[int(n * 0.95)] - s[int(n * 0.05)],
        "mean": mean,
        "std": var ** 0.5,
    }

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

        print("\n  baseline samples with platen CLEAR:", flush=True)
        clear = [grab_frame(spi_fd, poller, int_fd) for _ in range(3)]
        clear = [c for c in clear if c]
        for c in clear:
            print(f"    contrast={c['contrast']:5.0f} spread={c['spread']:5.0f} "
                  f"mean={c['mean']:6.0f} std={c['std']:6.1f}", flush=True)
        if not clear:
            print("    no usable clear baseline; aborting", flush=True)
            return
        base = {k: sum(c[k] for c in clear) / len(clear) for k in clear[0]}

        print("\n  >>> PRESS AND HOLD. Lift when told, about halfway. <<<\n", flush=True)
        time.sleep(2.0)

        print(f"  {'t':>3}  {'contrast':>8} {'spread':>7} {'mean':>7} {'std':>7}   phase",
              flush=True)
        samples = []
        for i in range(SAMPLES):
            if i == SAMPLES // 2:
                print("\n  >>> LIFT YOUR FINGER NOW <<<\n", flush=True)
            st = grab_frame(spi_fd, poller, int_fd)
            phase = "held" if i < SAMPLES // 2 else "lifted"
            if st is None:
                print(f"  {i:>3}  capture failed", flush=True)
                continue
            samples.append((phase, st))
            print(f"  {i:>3}  {st['contrast']:8.0f} {st['spread']:7.0f} "
                  f"{st['mean']:7.0f} {st['std']:7.1f}   {phase}", flush=True)
            time.sleep(INTERVAL)

        print("\n== separation between held and lifted ==")
        print(f"  {'metric':>9} {'clear':>9} {'held':>9} {'lifted':>9}  {'usable?':>8}")
        for key in ("contrast", "spread", "mean", "std"):
            held = [s[key] for p, s in samples if p == "held"]
            lift = [s[key] for p, s in samples if p == "lifted"]
            if not held or not lift:
                continue
            hmin, hmax = min(held), max(held)
            lmin, lmax = min(lift), max(lift)
            # Usable if the two ranges do not overlap at all.
            usable = "YES" if (hmax < lmin or lmax < hmin) else "no"
            print(f"  {key:>9} {base[key]:9.0f} "
                  f"{sum(held)/len(held):9.0f} {sum(lift)/len(lift):9.0f}  {usable:>8}"
                  f"   held[{hmin:.0f}..{hmax:.0f}] lifted[{lmin:.0f}..{lmax:.0f}]")
        print("\n  A metric marked YES separates the two states with no overlap and")
        print("  can drive lift detection directly. Anything else needs hysteresis.")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
