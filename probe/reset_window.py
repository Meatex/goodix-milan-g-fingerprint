#!/usr/bin/env python3
"""Chase the one non-zero response: 0010100000000000 at 0x10000.

It appeared on the first Goodix-framed transaction after a reset pulse and
never again. Either the part drives MISO only inside a short post-reset
window, or it answers exactly one transaction per reset, or it was a glitch.
These four tests separate those cases. Non-interactive.
"""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from goodix_frame_probe import (
    DEV_CONFIRM_ADDR,
    DEV_CONFIRM_VAL,
    goodix_read,
    goodix_write,
)
from spi_liveness import transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
RST_LINE = 130
SPEED_HZ = 4_800_000

DELAYS_MS = [0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 150, 200, 300, 500]


def reset_pulse(rst_fd, settle_s):
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(settle_s)


def show(label, rx):
    flag = "  <== NON-ZERO" if any(rx) else ""
    print(f"  {label:34s} {rx.hex()}{flag}")
    return any(rx)


def test_delay_sweep(spi_fd, rst_fd):
    print("== test 1: first framed read at varying delay after reset release ==")
    hits = 0
    for delay_ms in DELAYS_MS:
        reset_pulse(rst_fd, delay_ms / 1000.0)
        rx = goodix_read(spi_fd, DEV_CONFIRM_ADDR, 16)
        hits += show(f"delay {delay_ms:6.1f} ms", rx)
    print(f"  -> {hits}/{len(DELAYS_MS)} delays produced data\n")
    return hits


def test_rapid_poll(spi_fd, rst_fd):
    print("== test 2: 400 back-to-back framed reads after one reset ==")
    reset_pulse(rst_fd, 0.001)
    t0 = time.perf_counter()
    nonzero = []
    for i in range(400):
        rx = goodix_read(spi_fd, DEV_CONFIRM_ADDR, 16)
        if any(rx):
            nonzero.append((i, (time.perf_counter() - t0) * 1000, rx))
    print(f"  {len(nonzero)}/400 reads returned data")
    for i, ms, rx in nonzero[:12]:
        print(f"    read #{i:<4d} t=+{ms:8.3f} ms  {rx.hex()}")
    print()
    return len(nonzero)


def test_one_per_reset(spi_fd, rst_fd):
    print("== test 3: exact original sequence, fresh reset each time ==")
    expect = bytes([DEV_CONFIRM_VAL] * 8)
    hits = 0
    for trial in range(8):
        reset_pulse(rst_fd, 0.150)
        goodix_write(spi_fd, DEV_CONFIRM_ADDR, expect)
        rx = goodix_read(spi_fd, DEV_CONFIRM_ADDR, 8)
        hits += show(f"trial {trial + 1}", rx)
    print(f"  -> {hits}/8 trials reproduced the effect\n")
    return hits


def test_raw_after_reset(spi_fd, rst_fd):
    print("== test 4: unframed reads at the same post-reset timings ==")
    hits = 0
    for delay_ms in (0.2, 1, 5, 20, 150):
        reset_pulse(rst_fd, delay_ms / 1000.0)
        rx = transfer(spi_fd, b"\x00" * 24, SPEED_HZ)
        hits += show(f"raw, delay {delay_ms:6.1f} ms", rx)
    print(f"  -> {hits}/5 unframed reads produced data\n")
    return hits


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-window-rst", output_values=0)
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    t1 = test_delay_sweep(spi_fd, rst_fd)
    t2 = test_rapid_poll(spi_fd, rst_fd)
    t3 = test_one_per_reset(spi_fd, rst_fd)
    t4 = test_raw_after_reset(spi_fd, rst_fd)

    print("== verdict ==")
    if t1 == 0 and t2 == 0 and t3 == 0 and t4 == 0:
        print("  the single non-zero sample did not reproduce: treat it as a glitch")
        print("  -> Phase 1 (reverse the Windows driver) is the only way forward")
    elif t3 > 0:
        print("  the part answers one transaction per reset - a real protocol constraint")
    elif t1 > 0 or t2 > 0:
        print("  the part drives MISO inside a post-reset window - map that window next")
    else:
        print("  unframed reads also produce data: framing may be irrelevant")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
