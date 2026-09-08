#!/usr/bin/env python3
"""Properly test whether a finger changes anything.

The earlier touch test had two flaws:
  * it only ever read 64 bytes, while a Milan-F frame is ~88x108 = 9.5 KB,
    so image data following the descriptor could never have been seen
  * touch timing was blind, with no confirmation the finger was down

This version reads large buffers, counts down so the phases are unambiguous,
runs several touch/release cycles, and reports per-phase interrupt timing
statistics as well as frame contents.

Read-only: no 0xF0 writes.
"""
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
READ_FLAG = 0xF1

BIG_LENS = (256, 1024, 4096, 9600)


def reset_pulse(rst_fd, settle_s=0.002):
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(settle_s)


def framed_read(spi_fd, data_len, addr=0x10000):
    tx = bytearray(1 + 4 + 3 + data_len)
    tx[0] = READ_FLAG
    struct.pack_into(">I", tx, 1, addr)
    return transfer(spi_fd, bytes(tx), SPEED_HZ)


def describe(rx):
    """Summarise a frame: where data ends, how much entropy it carries."""
    last = max((i for i, b in enumerate(rx) if b), default=-1)
    nz = sum(1 for b in rx if b)
    uniq = len(set(rx))
    return f"len={len(rx):5d} last_nonzero={last:5d} nonzero={nz:5d} distinct_bytes={uniq:3d}"


def countdown(msg, seconds):
    print(f"\n  >>> {msg}")
    for s in range(seconds, 0, -1):
        print(f"      {s}...", end="\r", flush=True)
        time.sleep(1)
    print("      GO!        ")


def phase(spi_fd, rst_fd, int_fd, label, seconds, read_len):
    """Sample big frames and interrupt timing for one phase."""
    reset_pulse(rst_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    frames = Counter()
    edges = 0
    deadline = time.time() + seconds
    sample = None
    while time.time() < deadline:
        rx = framed_read(spi_fd, read_len)
        if sample is None:
            sample = rx
        frames[rx.hex()] += 1
        while poller.poll(0):
            g.read_event(int_fd)
            edges += 1
    print(f"  {label:22s} frames={sum(frames.values()):5d} distinct={len(frames):3d} "
          f"irq={edges / seconds:6.1f} ev/s")
    if sample is not None:
        print(f"      sample: {describe(sample)}")
    return frames, sample


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-deep-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-deep-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    print("== test 1: how far does the stream actually extend, untouched ==")
    reset_pulse(rst_fd)
    for length in BIG_LENS:
        rx = framed_read(spi_fd, length)
        print(f"  {describe(rx)}")
    print()

    print("== test 2: large-frame comparison, untouched vs finger ==")
    idle_frames, idle_sample = phase(spi_fd, rst_fd, int_fd, "untouched", 5.0, 4096)

    countdown("PUT YOUR FINGER ON THE SENSOR AND HOLD IT THERE", 3)
    down_frames, down_sample = phase(spi_fd, rst_fd, int_fd, "finger DOWN", 8.0, 4096)

    countdown("LIFT YOUR FINGER OFF THE SENSOR", 3)
    up_frames, _ = phase(spi_fd, rst_fd, int_fd, "finger UP again", 5.0, 4096)

    new = set(down_frames) - set(idle_frames) - set(up_frames)
    print(f"\n  frames seen ONLY while the finger was down: {len(new)}")
    for h in list(new)[:3]:
        print(f"    {h[:96]}")

    if idle_sample and down_sample and len(idle_sample) == len(down_sample):
        diff = [i for i, (a, b) in enumerate(zip(idle_sample, down_sample)) if a != b]
        print(f"  byte positions differing between idle and touched sample: {len(diff)}")
        if diff:
            print(f"    first differing offsets: {diff[:16]}")

    print("\n== test 3: repeated tap cycles, 64-byte frames ==")
    for cycle in range(2):
        countdown(f"TAP CYCLE {cycle + 1}: TOUCH the sensor", 2)
        t, _ = phase(spi_fd, rst_fd, int_fd, f"cycle{cycle + 1} touch", 3.0, 64)
        countdown(f"TAP CYCLE {cycle + 1}: RELEASE", 2)
        r, _ = phase(spi_fd, rst_fd, int_fd, f"cycle{cycle + 1} release", 3.0, 64)
        print(f"    distinct touch frames not in release: {len(set(t) - set(r))}")

    print("\n== verdict ==")
    print("  finger affects the stream" if new else "  no finger response at any read length")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
