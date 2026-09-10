#!/usr/bin/env python3
"""Find the finger-up threshold word that does NOT trip while a finger is held.

Why this probe exists
---------------------
The recovered up-transform (0x18000aebc) produces words like 0x136A: high byte
0x13, low byte v = (base>>1) + 0x15.  Programmed as-is, the arm trips 22.7 ms
later with the finger still down.  With a finger-present sample around 0x55 and
a high byte of 0x13 = 19, the sample is outside that limit before the first
sniff tick, which is exactly what we measured.

That is only consistent with the register holding a WINDOW, not a single
threshold: FDT fires when the sample leaves [lo, hi].  It also explains why the
down path never showed the bug - the down transform writes the same byte twice
(0xA4A4), so its byte order is unobservable.  The up path is the first table
with two different bytes, and it is the first thing to break.

So: hold a finger, and try each candidate word layout in turn.  The right one
stays silent for the whole hold window.  Only that one gets the lift test.

Candidates, with v = (base>>1) + 0x15 and c = 0x13 (fdtth-2 default):
  A  (c << 8) | v    literal reading of phase 2          - known to trip
  B  (v << 8) | c    byte-swapped by the writer 0x18000c764
  C  (v << 8) | v    phase 1 only, no phase-2 overlay
  D  (v << 8) | 0    upper limit only

Also samples register 0x00C8 with the finger down.  The vendor gates phase 2 on
it per channel; we read 0x0000, which is what makes the overlay hit every
channel.  If it is non-zero here, the overlay model itself needs revisiting.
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

OFFSET = 0x15          # 0x18000af93, fdtth == 0
COARSE = 0x13          # 0x18000b024, fdtth - 2 default
TRIAL_SECONDS = 4.0    # per candidate, finger held throughout
LIFT_SECONDS = 12.0


def channel_values(base):
    """Phase 1 of 0x18000aebc, kept as (v, channel_class) per channel."""
    out = []
    for i, w in enumerate(base):
        v = ((w >> 1) + OFFSET) & 0xFFFF
        if i in (10, 11):
            out.append((0, "zero"))
        elif i in (8, 9):
            out.append((v, "scaled"))
        else:
            out.append((v, "full"))
    return out


def build(base, layout):
    words = []
    for v, cls in channel_values(base):
        if cls == "zero":
            words.append(0x0000)
            continue
        lo = v & 0xFF
        if layout == "A":
            words.append((COARSE << 8) | lo)
        elif layout == "B":
            words.append((lo << 8) | COARSE)
        elif layout == "C":
            words.append((lo << 8) | lo)
        elif layout == "D":
            words.append((lo << 8))
        else:
            raise ValueError(layout)
    return words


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


def watch(spi_fd, poller, int_fd, armed_at, seconds, label):
    """Log every event; return the list of (age_ms, masked_status)."""
    events = []
    deadline = armed_at + seconds
    while time.perf_counter() < deadline:
        if not poller.poll(100):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        masked = st & 0x07FF
        age = (time.perf_counter() - armed_at) * 1000
        events.append((age, masked))
        print(f"      +{age:8.1f} ms  0x{masked:04X} "
              f"{STATUS_NAMES.get(masked, 'unknown')}  ({label})", flush=True)
    return events


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-order-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-order-int",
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
        print(f"  chipid 0x{(raw[2]<<24)|(raw[3]<<16)|(raw[0]<<8)|raw[1]:08X}",
              flush=True)
        wake(spi_fd)
        if gx.read16(spi_fd, 0x0126) & 0x0400:
            for addr, value in DLCFG_TYPE2:
                gx.write16(spi_fd, addr, value)
        gx.write16(spi_fd, 0x0124, 0x00FF)

        print("  calibrating (KEEP SENSOR CLEAR)", flush=True)
        time.sleep(0.5)
        read_fdt_base(spi_fd)
        clear_base = read_fdt_base(spi_fd)
        down_th = postprocess(clear_base)
        print("  clear base : " + " ".join(f"{w:04X}" for w in clear_base),
              flush=True)

        print("\n  >>> PRESS AND HOLD - DO NOT LIFT UNTIL TOLD <<<\n", flush=True)
        arm(spi_fd, poller, int_fd, FDT_DOWN, down_th)
        deadline = time.time() + 30
        got = False
        while time.time() < deadline:
            if not poller.poll(200):
                continue
            g.read_event(int_fd)
            st = gx.read16(spi_fd, 0x0126)
            gx.write16(spi_fd, 0x0124, st)
            if (st & 0x07FF) == 0x0002:
                got = True
                break
        if not got:
            print("  no press detected; aborting", flush=True)
            return
        print("  finger DOWN\n", flush=True)

        base = read_fdt_base(spi_fd)
        touch = gx.read16(spi_fd, 0x00C8)
        cfg82 = gx.read16(spi_fd, 0x0082)
        print("  present base : " + " ".join(f"{w:04X}" for w in base), flush=True)
        print(f"  0x00C8 (touch flags, vendor gates phase 2 on this) = 0x{touch:04X}",
              flush=True)
        print(f"  0x0082 (DlCfg direction/config)                    = 0x{cfg82:04X}",
              flush=True)
        print("  v per channel: " +
              " ".join(f"{v:02X}" for v, _ in channel_values(base)), flush=True)

        results = {}
        for layout in ("A", "B", "C", "D"):
            words = build(base, layout)
            print(f"\n  -- candidate {layout}: " +
                  " ".join(f"{w:04X}" for w in words), flush=True)
            armed_at = arm(spi_fd, poller, int_fd, FDT_UP, words)
            ev = watch(spi_fd, poller, int_fd, armed_at, TRIAL_SECONDS,
                       "held")
            results[layout] = ev
            if not ev:
                print("      silent for the whole hold", flush=True)

        quiet = [k for k, v in results.items() if not v]
        print("\n== hold phase verdict ==", flush=True)
        for k in ("A", "B", "C", "D"):
            n = len(results[k])
            first = f", first at {results[k][0][0]:.1f} ms" if n else ""
            print(f"  {k}: {n} event(s){first}", flush=True)

        if not quiet:
            print("\n  Every layout tripped while held. The window model is wrong;")
            print("  the up arm needs something beyond the threshold word.")
            return

        pick = quiet[0]
        words = build(base, pick)
        print(f"\n  Testing lift response with candidate {pick}.", flush=True)
        armed_at = arm(spi_fd, poller, int_fd, FDT_UP, words)
        print("\n  >>> NOW LIFT YOUR FINGER <<<\n", flush=True)
        ev = watch(spi_fd, poller, int_fd, armed_at, LIFT_SECONDS, "after lift")

        print("\n== verdict ==", flush=True)
        if ev:
            print(f"  Candidate {pick} is the finger-up signal: silent while held,"
                  f" fired {ev[0][0]:.0f} ms after arming when you lifted.")
            print(f"  Status word 0x{ev[0][1]:04X}. Port this layout to the driver.")
        else:
            print(f"  Candidate {pick} never fires - silent while held AND on lift.")
            print("  Its window is simply too wide; not a lift detector.")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
