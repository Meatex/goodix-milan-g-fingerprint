#!/usr/bin/env python3
"""Align the Goodix response frame and map readable registers.

Confirmed so far:
  * 0xF1 + addr(4, BE) + dummy(3) + data returns deterministic data
  * unframed reads return nothing, so the framing is right
  * the device answers only while it is awake: reads must start within
    ~20 ms of reset release, and continuous traffic keeps it awake
  * a 0xF0 write to 0x10000 silences it until the next reset - avoided here

Open questions answered by this script:
  1. where in the returned buffer does the payload really start
  2. how many dummy bytes the part actually wants
  3. which registers return data, and what they contain

Everything is captured to a JSON trace for the regression corpus. Read-only:
no 0xF0 writes are issued.
"""
import json
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
RST_LINE = 130
SPEED_HZ = 4_800_000
READ_FLAG = 0xF1
TRACE_PATH = "/home/skinny/Projects/fingerprint/phase0/trace-registers.json"

trace = []


def reset_pulse(rst_fd, settle_s=0.001):
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(settle_s)


def raw_frame_read(spi_fd, addr, dummy_len, data_len):
    """Full-duplex transfer; returns the complete rx buffer, prefix included."""
    tx = bytearray(1 + 4 + dummy_len + data_len)
    tx[0] = READ_FLAG
    struct.pack_into(">I", tx, 1, addr)
    rx = transfer(spi_fd, bytes(tx), SPEED_HZ)
    trace.append(
        {"addr": addr, "dummy": dummy_len, "tx": bytes(tx).hex(), "rx": rx.hex()}
    )
    return rx


def test_full_frame(spi_fd, rst_fd):
    print("== test 1: complete rx buffer, prefix included (addr 0x10000) ==")
    reset_pulse(rst_fd)
    rx = raw_frame_read(spi_fd, 0x10000, 3, 32)
    print(f"  tx prefix was: f1 00 01 00 00 | 00 00 00 (dummy)")
    print(f"  full rx      : {rx.hex()}")
    print("  byte index   : " + " ".join(f"{i:02d}" for i in range(min(len(rx), 20))))
    print("  first 20     : " + " ".join(f"{b:02x}" for b in rx[:20]))
    first = next((i for i, b in enumerate(rx) if b), None)
    print(f"  first non-zero byte at index {first}\n")


def test_dummy_lengths(spi_fd, rst_fd):
    print("== test 2: dummy-byte count sweep (payload should shift, not change) ==")
    reset_pulse(rst_fd)
    for dummy in range(0, 9):
        rx = raw_frame_read(spi_fd, 0x10000, dummy, 16)
        payload = rx[1 + 4 + dummy:]
        print(f"  dummy={dummy}: payload={payload.hex()}  (full={rx.hex()})")
    print()


def test_read_length(spi_fd, rst_fd):
    print("== test 3: does the payload extend past 16 bytes ==")
    reset_pulse(rst_fd)
    for length in (8, 16, 32, 64):
        rx = raw_frame_read(spi_fd, 0x10000, 3, length)
        print(f"  len={length:3d}: {rx[8:].hex()}")
    print()


def test_address_scan(spi_fd, rst_fd):
    print("== test 4: register scan, 16 bytes each, device kept awake ==")
    addrs = [0x00000, 0x10000]
    addrs += [0x10000 + off for off in range(0x10, 0x101, 0x10)]
    addrs += [0x10364, 0x1058C, 0x10D32, 0x20000, 0x22C8C, 0x30000]
    reset_pulse(rst_fd)
    responders = 0
    for addr in addrs:
        rx = raw_frame_read(spi_fd, addr, 3, 16)
        payload = rx[8:]
        if any(payload):
            responders += 1
            print(f"  0x{addr:05X} -> {payload.hex()}")
    print(f"  {responders}/{len(addrs)} addresses returned data")
    print("  (identical payloads across addresses mean the part ignores the address)\n")


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-align-rst", output_values=0)
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    test_full_frame(spi_fd, rst_fd)
    test_dummy_lengths(spi_fd, rst_fd)
    test_read_length(spi_fd, rst_fd)
    test_address_scan(spi_fd, rst_fd)

    with open(TRACE_PATH, "w") as fh:
        json.dump(trace, fh, indent=1)
    print(f"== {len(trace)} transactions written to {TRACE_PATH} ==")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
