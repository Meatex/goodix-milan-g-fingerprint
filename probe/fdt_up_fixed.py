#!/usr/bin/env python3
"""Test the real finger-up threshold transform recovered from gfspi.dll.

Our up thresholds were wrong. The vendor uses a DIFFERENT post-processor for
the up set than for the down set:

  down, 0x18000ae34:   t = base >> 1
  up,   0x18000aebc:   t = (base >> 1) + fdtth      (18000af58)
                       t = (base >> 1) + 0x15       (18000af93, when fdtth==0)

then both pack t into both bytes, keep only the high byte for channels 8 and
9, and zero channels 10 and 11. fdtth comes from OTP ([0x180040d4c]); we never
read OTP, so the 0x15 (21) branch applies.

Without that offset the comparator sits outside its window the instant it is
armed, which is exactly the artifact we measured: 0x0200 at ~23 ms after every
arm, held or not, and never a real lift.

Success here means: no event while you hold, one event when you lift.
"""
import os
import select
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from fdt_calib import (
    DLCFG_TYPE2, FDT_DOWN, FDT_REGS, STATUS_NAMES,
    postprocess, read_fdt_base, reset_pulse, wake,
)
from fdt_loop import FDT_UP

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
HOLD_SECONDS = 25.0

# [0x180040d4c] is the OTP-derived fdtth. We do not read OTP, so the driver's
# zero branch applies and the offset is 0x15.
FDT_UP_OFFSET = 0x15

def postprocess_up(words, offset=FDT_UP_OFFSET, touchflags=0x0000):
    """0x18000aebc, both phases. Differs from the down transform in three
    ways, not one - the offset alone is not enough:

      phase 1 (0x18000af24-0x18000afce):
        v      = (raw >> 1) + offset        ; offset = fdtth, else 0x15
        scaled = (v * 256) & 0xFFFF         ; x256, where down uses x128
        i in 0..7  -> scaled | v
        i in 8,9   -> scaled
        i in 10,11 -> 0

      phase 2 (0x18000afde-0x18000b04c), gated per channel on a bitmap the
      caller takes from live register 0x00C8 (0x18000baab):
        bit set   -> leave the channel alone
        bit clear -> channel = ((fdtth - 2) << 8) | high_byte(channel)
                     with 0x13 substituted when fdtth is 0
      Measured on this unit, 0x00C8 reads 0x0000 with a finger down, so every
      channel takes the else branch.
    """
    hi_byte = (offset - 2) & 0xFF if offset != FDT_UP_OFFSET else 0x13
    out = []
    for i, w in enumerate(words):
        v = ((w >> 1) + offset) & 0xFFFF
        scaled = (v * 256) & 0xFFFF
        if i in (10, 11):
            val = 0x0000
        elif i in (8, 9):
            val = scaled
        else:
            val = (scaled | v) & 0xFFFF

        if not ((touchflags >> i) & 1):
            val = ((hi_byte << 8) | ((val >> 8) & 0xFF)) & 0xFFFF
        out.append(val)
    return out

def drain(poller, int_fd):
    while poller.poll(0):
        g.read_event(int_fd)


def arm(spi_fd, poller, int_fd, table, thresholds):
    for addr, value in table:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)
    return time.perf_counter()


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-upfix-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-upfix-int",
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
        print("  down thresholds: " + " ".join(f"{t:04X}" for t in down_th), flush=True)

        print("\n  >>> PRESS AND HOLD THE SENSOR <<<\n", flush=True)
        arm(spi_fd, poller, int_fd, FDT_DOWN, down_th)
        got = None
        deadline = time.time() + 30
        while time.time() < deadline:
            if not poller.poll(200):
                continue
            g.read_event(int_fd)
            st = gx.read16(spi_fd, 0x0126)
            gx.write16(spi_fd, 0x0124, st)
            if (st & 0x07FF) == 0x0002:
                got = st
                break
        if got is None:
            print("  no press detected; aborting", flush=True)
            return
        print("  finger DOWN", flush=True)

        base = read_fdt_base(spi_fd)
        old_th = postprocess(base)
        new_th = postprocess_up(base)
        print("  raw base   : " + " ".join(f"{w:04X}" for w in base), flush=True)
        print("  OLD up (no offset): " + " ".join(f"{t:04X}" for t in old_th), flush=True)
        print("  NEW up (+0x15)    : " + " ".join(f"{t:04X}" for t in new_th), flush=True)

        armed_at = arm(spi_fd, poller, int_fd, FDT_UP, new_th)
        print(f"\n  armed for lift. KEEP HOLDING {HOLD_SECONDS:.0f} s, then lift when told.",
              flush=True)
        print("  Any event before you lift is still an artifact.\n", flush=True)

        events = []
        lift_prompt_at = armed_at + HOLD_SECONDS * 0.6
        prompted = False
        deadline = armed_at + HOLD_SECONDS
        while time.perf_counter() < deadline:
            if not prompted and time.perf_counter() >= lift_prompt_at:
                print("\n  >>> NOW LIFT YOUR FINGER <<<\n", flush=True)
                prompted = True
            if not poller.poll(100):
                continue
            g.read_event(int_fd)
            st = gx.read16(spi_fd, 0x0126)
            gx.write16(spi_fd, 0x0124, st)
            masked = st & 0x07FF
            age = (time.perf_counter() - armed_at) * 1000
            phase = "AFTER lift prompt" if prompted else "while HOLDING"
            events.append((age, masked, prompted))
            print(f"    +{age:8.1f} ms  0x{masked:04X} {STATUS_NAMES.get(masked,'unknown')}"
                  f"   ({phase})", flush=True)

        print("\n== verdict ==")
        early = [e for e in events if not e[2]]
        late = [e for e in events if e[2]]
        if not early and late:
            print("  CORRECT: nothing while held, event(s) only after the lift.")
            print("  The +0x15 offset fixes finger-up; port it to the C driver.")
        elif early and early[0][0] < 100:
            print(f"  Still artifacting: first event at {early[0][0]:.1f} ms while held.")
            print("  The offset alone is not sufficient.")
        elif not events:
            print("  No events at all - thresholds may now be too wide to ever trip.")
        else:
            print("  Mixed result; see the timeline above.")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
