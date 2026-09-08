#!/usr/bin/env python3
"""Does the streamed block react to a finger, and which flag byte drives it?

Established:
  * the part ignores the 4-byte address and streams a fixed block
  * the block starts at rx byte 1: 00 08 a4 00 22 00 00 00 | 00 10 10 ...
  * only a 0xF1-led frame elicits it; all-zero transmit gets nothing
  * it answers only while awake (start within ~20 ms of reset, keep talking)

If the block changes under a finger, this is a live report stream and a
libfprint image driver is reachable. If it never changes, it is a static
device descriptor and the capture path still needs an unlock sequence.

Read-only: no 0xF0 writes, which are known to silence the part.
"""
import json
import os
import select
import struct
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
SPEED_HZ = 4_800_000
READ_LEN = 64
TRACE_PATH = "/home/skinny/Projects/fingerprint/phase0/trace-touch.json"

trace = []


def reset_pulse(rst_fd, settle_s=0.002):
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(settle_s)


def framed_read(spi_fd, flag=0xF1, addr=0x10000, data_len=READ_LEN):
    tx = bytearray(1 + 4 + 3 + data_len)
    tx[0] = flag
    struct.pack_into(">I", tx, 1, addr)
    return transfer(spi_fd, bytes(tx), SPEED_HZ)


def collect(spi_fd, rst_fd, seconds, label):
    """Read continuously; return a histogram of distinct full frames."""
    reset_pulse(rst_fd)
    seen = Counter()
    first_seen = {}
    deadline = time.time() + seconds
    n = 0
    t0 = time.perf_counter()
    while time.time() < deadline:
        rx = framed_read(spi_fd)
        h = rx.hex()
        if h not in first_seen:
            first_seen[h] = (time.perf_counter() - t0) * 1000
        seen[h] += 1
        n += 1
    trace.append({"phase": label, "reads": n, "distinct": len(seen)})
    print(f"  {label}: {n} reads, {len(seen)} distinct frame(s)")
    for h, count in seen.most_common(6):
        print(f"    x{count:<5d} first@{first_seen[h]:8.1f}ms  {h[:80]}")
    return seen


def test_touch(spi_fd, rst_fd):
    print("== test 1: idle vs finger ==")
    idle = collect(spi_fd, rst_fd, 5.0, "untouched")
    print("\n  >>> PRESS AND HOLD A FINGER ON THE SENSOR NOW (8 s) <<<")
    time.sleep(1.0)
    touched = collect(spi_fd, rst_fd, 8.0, "finger down")
    new = set(touched) - set(idle)
    print(f"\n  frames unique to the touched phase: {len(new)}")
    for h in list(new)[:5]:
        print(f"    {h[:80]}")
    if new:
        print("  -> THE STREAM RESPONDS TO A FINGER")
    else:
        print("  -> no change; static descriptor, capture needs an unlock sequence")
    print()
    return bool(new)


def test_flags(spi_fd, rst_fd):
    print("== test 2: which leading flag byte elicits a response (0xF0 skipped) ==")
    reset_pulse(rst_fd)
    for flag in (0x00, 0x0F, 0x55, 0x90, 0xA0, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xFE, 0xFF):
        rx = framed_read(spi_fd, flag=flag, data_len=16)
        tag = "data" if any(rx) else "silent"
        print(f"  flag 0x{flag:02X}: {tag:6s} {rx.hex()}")
    print()


def test_irq_sync(spi_fd, rst_fd, chip_fd):
    print("== test 3: read on each interrupt edge (does the block advance) ==")
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-touch-int",
    )
    reset_pulse(rst_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    seen = Counter()
    captured = 0
    deadline = time.time() + 5.0
    while captured < 25 and time.time() < deadline:
        if not poller.poll(200):
            continue
        g.read_event(int_fd)
        rx = framed_read(spi_fd, data_len=32)
        seen[rx.hex()] += 1
        captured += 1
    print(f"  {captured} interrupt-synced reads, {len(seen)} distinct frame(s)")
    for h, count in seen.most_common(5):
        print(f"    x{count:<4d} {h[:80]}")
    os.close(int_fd)
    print()


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-touch-rst", output_values=0)
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    reacts = test_touch(spi_fd, rst_fd)
    test_flags(spi_fd, rst_fd)
    test_irq_sync(spi_fd, rst_fd, chip_fd)

    with open(TRACE_PATH, "w") as fh:
        json.dump(trace, fh, indent=1)

    print("== verdict ==")
    print(
        "  live report stream - pursue image capture"
        if reacts
        else "  static descriptor - the unlock/capture command must come from RE"
    )

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
