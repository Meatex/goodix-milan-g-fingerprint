#!/usr/bin/env python3
"""Characterise FDT timing and correctness, so the driver stops guessing.

Two open questions from the enrol runs:

  1. While a finger is held down, does the up-arm report 0x0200 anyway? If it
     does, "finger up" is not a lift signal and the driver must not treat it
     as one.
  2. What is the real latency between arming and a genuine event? The driver
     currently discards anything inside 250 ms as an arming artifact, which
     threw away 20 consecutive real lifts in one run. That number needs to
     come from measurement, not from a guess.

Modes:
  hold  - arm for lift, then log every event for 20 s while you HOLD still.
          Any 0x0200 here is spurious by definition.
  taps  - repeated press/lift cycles, logging the latency of each event
          relative to its arm, and whether any cycle timed out.

Every event is logged with its age since the arm that preceded it, so the
settle window can be chosen from the distribution instead of invented.
"""
import os
import select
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
HOLD_SECONDS = 20.0
TAP_CYCLES = 8


def drain(poller, int_fd):
    n = 0
    while poller.poll(0):
        g.read_event(int_fd)
        n += 1
    return n


def arm(spi_fd, poller, int_fd, table, thresholds):
    for addr, value in table:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    dropped = drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)
    return time.perf_counter(), dropped


def collect(spi_fd, poller, int_fd, armed_at, seconds, label, rearm=None):
    """Log every event with its age since arming. Never filters."""
    events = []
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        if not poller.poll(100):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        masked = st & 0x07FF
        age = (time.perf_counter() - armed_at) * 1000
        events.append((age, masked))
        print(f"    [{label}] +{age:8.1f} ms  0x{masked:04X}  "
              f"{STATUS_NAMES.get(masked, 'unknown')}", flush=True)
        if rearm is not None:
            armed_at, _ = rearm()
    return events


def bringup(spi_fd, rst_fd):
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


def wait_for(spi_fd, poller, int_fd, want, timeout_s):
    """Return (age_ms, ignored_list) for the first matching event."""
    start = time.perf_counter()
    ignored = []
    deadline = start + timeout_s
    while time.perf_counter() < deadline:
        if not poller.poll(100):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        masked = st & 0x07FF
        if masked == want:
            return (time.perf_counter() - start) * 1000, ignored
        ignored.append(masked)
    return None, ignored


def mode_hold(spi_fd, poller, int_fd, rst_fd):
    print("== MODE: long hold ==", flush=True)
    bringup(spi_fd, rst_fd)
    print("  calibrating (KEEP CLEAR)", flush=True)
    time.sleep(0.5)
    read_fdt_base(spi_fd)
    down_th = postprocess(read_fdt_base(spi_fd))

    print("\n  >>> PRESS AND HOLD THE SENSOR NOW, AND DO NOT LIFT <<<\n", flush=True)
    armed_at, _ = arm(spi_fd, poller, int_fd, FDT_DOWN, down_th)
    age, ignored = wait_for(spi_fd, poller, int_fd, 0x0002, 30.0)
    if age is None:
        print("  never saw finger-down; aborting hold test", flush=True)
        return
    print(f"  finger DOWN after {age:.0f} ms (ignored {ignored})", flush=True)

    up_th = postprocess(read_fdt_base(spi_fd))
    print("  up thresholds: " + " ".join(f"{t:04X}" for t in up_th), flush=True)

    armed_at, dropped = arm(spi_fd, poller, int_fd, FDT_UP, up_th)
    print(f"  armed for lift (drained {dropped} pre-arm edges)", flush=True)
    print(f"  KEEP HOLDING for {HOLD_SECONDS:.0f} s. Any 0x0200 below is SPURIOUS.\n",
          flush=True)

    events = collect(spi_fd, poller, int_fd, armed_at, HOLD_SECONDS, "hold")
    ups = [(age, s) for age, s in events if s == 0x0200]
    print(f"\n  {len(events)} events while held; {len(ups)} were 0x0200 (spurious lifts)")
    if ups:
        print(f"  earliest spurious lift at +{ups[0][0]:.1f} ms after arming")
        print("  -> 0x0200 alone does NOT mean the finger left the sensor")
    else:
        print("  -> 0x0200 is a trustworthy lift signal; no spurious ones while held")


def mode_taps(spi_fd, poller, int_fd, rst_fd):
    print("== MODE: repeated taps ==", flush=True)
    bringup(spi_fd, rst_fd)
    print("  calibrating (KEEP CLEAR)", flush=True)
    time.sleep(0.5)
    read_fdt_base(spi_fd)
    down_th = postprocess(read_fdt_base(spi_fd))

    down_ages, up_ages, misses = [], [], 0
    for cycle in range(1, TAP_CYCLES + 1):
        print(f"\n  cycle {cycle}/{TAP_CYCLES}: PRESS", flush=True)
        arm(spi_fd, poller, int_fd, FDT_DOWN, down_th)
        age, ignored = wait_for(spi_fd, poller, int_fd, 0x0002, 20.0)
        if age is None:
            print(f"    MISSED press (ignored {ignored})", flush=True)
            misses += 1
            continue
        down_ages.append(age)
        print(f"    down after {age:7.0f} ms" +
              (f"  (ignored {ignored})" if ignored else ""), flush=True)

        up_th = postprocess(read_fdt_base(spi_fd))
        print("    LIFT", flush=True)
        arm(spi_fd, poller, int_fd, FDT_UP, up_th)
        age, ignored = wait_for(spi_fd, poller, int_fd, 0x0200, 20.0)
        if age is None:
            print(f"    MISSED lift (ignored {ignored})", flush=True)
            misses += 1
            continue
        up_ages.append(age)
        print(f"    up   after {age:7.0f} ms" +
              (f"  (ignored {ignored})" if ignored else ""), flush=True)

        for reg, value in zip(FDT_REGS, down_th):
            gx.write16(spi_fd, reg, value)

    def stats(name, xs):
        if not xs:
            print(f"  {name}: none")
            return
        xs = sorted(xs)
        print(f"  {name}: n={len(xs)} min={xs[0]:.0f} median={xs[len(xs)//2]:.0f} "
              f"max={xs[-1]:.0f} ms")

    print("\n== latency after arming ==")
    stats("finger-down", down_ages)
    stats("finger-up  ", up_ages)
    print(f"  missed events: {misses}")
    fastest = min(down_ages + up_ages) if (down_ages or up_ages) else None
    if fastest is not None:
        print(f"\n  fastest genuine event: {fastest:.0f} ms after arming")
        print(f"  -> any settle window must be well below that; the driver "
              f"currently uses 250 ms")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "hold"
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-beh-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-beh-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

    try:
        if mode == "taps":
            mode_taps(spi_fd, poller, int_fd, rst_fd)
        else:
            mode_hold(spi_fd, poller, int_fd, rst_fd)
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
