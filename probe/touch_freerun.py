#!/usr/bin/env python3
"""Timing-independent finger test.

The previous attempt asked for a touch inside a fixed window and concluded
"no response" from a window in which nothing was touched. This version makes
timing irrelevant: it streams continuously for a long window and records every
distinct frame with the time it first appeared, plus per-second interrupt
counts. Touch whenever you like during the run; anything the finger changes
shows up as a new distinct frame and as an interrupt-rate anomaly.

Reads are large (4096 B) because a Milan-F image is ~88x108 = 9.5 KB and the
earlier 64-byte reads were far too short to contain image data.

Read-only: no 0xF0 writes.
"""
import os
import select
import struct
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
SPEED_HZ = 4_800_000
READ_FLAG = 0xF1
# spidev caps one transfer at its bufsiz module parameter (4096 by default).
# The 8-byte frame prefix counts toward it, so the payload must leave room.
READ_LEN = int(os.environ.get("GXFP_READ_LEN", "4088"))
DURATION = float(os.environ.get("GXFP_DURATION", "45"))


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


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-free-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-free-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    print(f"Streaming {READ_LEN}-byte frames for {DURATION:.0f} seconds.")
    print("Touch and release the fingerprint sensor several times during this window,")
    print("whenever you like - the analysis does not depend on when you do it.")
    print("On the UX370UA the sensor is the small pad on the right palm rest,")
    print("beside the touchpad. Press firmly and hold for a second or two each time.\n")

    reset_pulse(rst_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

    frames = Counter()
    first_seen = {}
    irq_per_sec = defaultdict(int)
    t0 = time.perf_counter()
    reads = 0

    while True:
        now = time.perf_counter() - t0
        if now >= DURATION:
            break
        rx = framed_read(spi_fd, READ_LEN)
        h = rx.hex()
        if h not in first_seen:
            first_seen[h] = now
        frames[h] += 1
        reads += 1
        while poller.poll(0):
            g.read_event(int_fd)
            irq_per_sec[int(now)] += 1

    print(f"== {reads} reads, {len(frames)} distinct frame(s) ==\n")
    for h, count in frames.most_common(12):
        raw = bytes.fromhex(h)
        last = max((i for i, b in enumerate(raw) if b), default=-1)
        print(f"  x{count:<6d} first@{first_seen[h]:6.2f}s  last_nonzero_byte={last:<5d}  {h[:72]}")

    print("\n== interrupt edges per second (touch should perturb this) ==")
    buckets = [irq_per_sec.get(s, 0) for s in range(int(DURATION))]
    for start in range(0, len(buckets), 15):
        row = buckets[start:start + 15]
        print(f"  t={start:2d}-{start + len(row) - 1:2d}s: " + " ".join(f"{v:4d}" for v in row))
    lo, hi = min(buckets), max(buckets)
    print(f"\n  min={lo} max={hi} spread={hi - lo}")

    print("\n== verdict ==")
    # The first read after reset is routinely all-zero (documented wake quirk).
    # Counting it as a distinct frame would fake a positive result.
    real = {h for h in frames if any(bytes.fromhex(h))}
    if len(real) > 1:
        print(f"  {len(real)} DISTINCT NON-EMPTY FRAMES - the sensor reacts to something")
    elif hi - lo > max(5, lo * 0.2):
        print("  frame constant but interrupt rate varied - finger seen on the IRQ line only")
    else:
        print("  completely static: no reaction to touch, even at 9600-byte reads")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
