#!/usr/bin/env python3
"""Read Milan-F registers using the protocol recovered from gfspi.dll.

Previous probing used a 32-bit address inside the 0xF1 frame, which the chip
ignores, so every read returned the same block. This uses the real sequence:
0xF0 + 16-bit big-endian address, then a separate 0xF1 burst read.

Success looks like: different addresses returning different data.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
RST_LINE = 130
TRACE = "/home/skinny/Projects/fingerprint/phase0/trace-regdump.json"


def reset_pulse(rst_fd, settle_s=0.002):
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(settle_s)


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-reg-rst", output_values=0)
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)

    results = {}

    print("== separate-CS reads (matches gfspi.dll exactly) ==")
    reset_pulse(rst_fd)
    for addr in (0x0000, 0x0002, 0x0004, 0x0006, 0x0008, 0x000A,
                 0x0100, 0x0142, 0x0200, 0x0800, 0x1000, 0x2000,
                 0x4000, 0x8000, 0xC000, 0xFFFF):
        data = gx.read(spi_fd, addr, 16)
        results[f"sep:{addr:04x}"] = data.hex()
        print(f"  0x{addr:04X}: {data.hex()}")

    print("\n== same addresses, single-CS variant ==")
    reset_pulse(rst_fd)
    for addr in (0x0000, 0x0002, 0x0100, 0x1000, 0x8000):
        data = gx.read_combined(spi_fd, addr, 16)
        results[f"comb:{addr:04x}"] = data.hex()
        print(f"  0x{addr:04X}: {data.hex()}")

    print("\n== do distinct addresses give distinct data ==")
    reset_pulse(rst_fd)
    seen = {}
    for addr in range(0x0000, 0x0400, 0x20):
        data = gx.read(spi_fd, addr, 8)
        seen.setdefault(data.hex(), []).append(addr)
    print(f"  {len(seen)} distinct payload(s) across {0x400 // 0x20} addresses")
    for payload, addrs in list(seen.items())[:8]:
        rng = f"0x{addrs[0]:04X}" + (f"..0x{addrs[-1]:04X} ({len(addrs)})" if len(addrs) > 1 else "")
        print(f"    {payload}  <- {rng}")

    print("\n== chip id candidates (16-bit big endian) ==")
    reset_pulse(rst_fd)
    for addr in (0x0000, 0x0002, 0x0004, 0x0142, 0x0220):
        print(f"  read16(0x{addr:04X}) = 0x{gx.read16(spi_fd, addr):04X}")

    with open(TRACE, "w") as fh:
        json.dump(results, fh, indent=1)

    print("\n== verdict ==")
    distinct = len({v for k, v in results.items() if k.startswith("sep:")})
    if distinct > 1:
        print(f"  {distinct} distinct payloads -> ADDRESSING WORKS, register map is readable")
    else:
        print("  still one payload for every address -> addressing still not engaged")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
