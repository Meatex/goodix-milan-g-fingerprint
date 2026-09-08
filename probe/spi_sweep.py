#!/usr/bin/env python3
"""Determine whether the GXFP3200 ever drives MISO.

The sensor is confirmed alive: releasing reset (gpiochip0 line 130) starts a
~50 Hz edge train on its interrupt line (line 88), and asserting reset stops
it. Yet every SPI read returns 0x00. This sweeps the plausible causes:

  1. wrong SPI mode / clock rate
  2. reads not synchronised to the sensor's data-ready pulse
  3. MISO pad not muxed to GSPI0 (checked separately via pinctrl debugfs)

Any non-zero byte anywhere means the link works and only framing is unknown.
"""
import os
import select
import struct
import sys
import time
import fcntl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import SPI_IOC_WR_MODE, transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130

MODES = (0, 1, 2, 3)
SPEEDS = (1_000_000, 4_800_000, 9_600_000)
XFER_LEN = 32

nonzero_hits = []


def try_read(spi_fd, mode, speed, tx_fill, tag):
    fcntl.ioctl(spi_fd, SPI_IOC_WR_MODE, struct.pack("B", mode))
    rx = transfer(spi_fd, bytes([tx_fill]) * XFER_LEN, speed)
    interesting = any(b != 0x00 for b in rx)
    if interesting:
        nonzero_hits.append((tag, mode, speed, tx_fill, rx))
        print(f"  {tag:24s} mode={mode} {speed//1000:5d}kHz tx=0x{tx_fill:02x} -> {rx.hex()}  <== NON-ZERO")
    else:
        print(f"  {tag:24s} mode={mode} {speed//1000:5d}kHz tx=0x{tx_fill:02x} -> all zero")
    return interesting


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-sweep-rst", output_values=0)

    print("== releasing reset ==")
    time.sleep(0.05)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(0.3)

    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-sweep-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    print("\n== free-running mode/speed sweep ==")
    for mode in MODES:
        for speed in SPEEDS:
            for tx_fill in (0x00, 0xFF):
                try_read(spi_fd, mode, speed, tx_fill, "free-run")

    print("\n== reads synchronised to the interrupt pulse ==")
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    for mode in MODES:
        captured = 0
        deadline = time.time() + 3.0
        while captured < 3 and time.time() < deadline:
            if not poller.poll(200):
                continue
            ev = g.read_event(int_fd)
            kind = "rise" if ev.id == g.EVENT_RISING else "fall"
            try_read(spi_fd, mode, 4_800_000, 0x00, f"post-{kind}")
            captured += 1

    print("\n== summary ==")
    if nonzero_hits:
        print(f"  {len(nonzero_hits)} configuration(s) produced data - the SPI link works")
        for tag, mode, speed, tx, rx in nonzero_hits[:10]:
            print(f"    {tag} mode={mode} {speed}Hz tx=0x{tx:02x}: {rx.hex()}")
    else:
        print("  MISO never left 0x00 under any mode, speed, or timing")
        print("  -> next suspect is pad muxing on GSPI0_MISO (SPT-LP pin 41 / GPP_B17)")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
