#!/usr/bin/env python3
"""Speak Goodix's SPI register protocol to the GXFP3200.

Framing taken from the in-tree driver drivers/hid/hid-goodix-spi.c, which
targets different Goodix silicon but the same vendor register-access scheme:

    read :  0xF1 + addr(4, big endian) + dummy(3) + data
    write:  0xF0 + addr(4, big endian) + data

That driver's presence check (goodix_dev_confirm) writes 0xAA eight times to
register 0x10000 and reads it back. If this sensor echoes the pattern, the
link works and the silicon speaks standard Goodix SPI. If it stays at 0x00,
the part needs an authenticated wake before it will drive MISO at all.
"""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
SPEED_HZ = 4_800_000

WRITE_FLAG = 0xF0
READ_FLAG = 0xF1
TRANS_PREFIX_LEN = 1
REGISTER_WIDTH = 4
READ_DUMMY_LEN = 3
READ_PREFIX_LEN = TRANS_PREFIX_LEN + REGISTER_WIDTH + READ_DUMMY_LEN
WRITE_PREFIX_LEN = TRANS_PREFIX_LEN + REGISTER_WIDTH

DEV_CONFIRM_ADDR = 0x10000
DEV_CONFIRM_VAL = 0xAA
RESET_DELAY_MS = 150

# Addresses the HID sibling uses; harmless to read on any Goodix part.
SCAN_ADDRS = [
    (0x10000, "dev confirm scratch"),
    (0x1058C, "hid descriptor"),
    (0x10364, "hid command"),
    (0x10D32, "hid signature"),
    (0x00000, "address zero"),
]


def goodix_read(spi_fd, addr, length):
    tx = bytearray(READ_PREFIX_LEN + length)
    tx[0] = READ_FLAG
    struct.pack_into(">I", tx, TRANS_PREFIX_LEN, addr)
    rx = transfer(spi_fd, bytes(tx), SPEED_HZ)
    return rx[READ_PREFIX_LEN:]


def goodix_write(spi_fd, addr, payload: bytes):
    tx = bytearray(WRITE_PREFIX_LEN + len(payload))
    tx[0] = WRITE_FLAG
    struct.pack_into(">I", tx, TRANS_PREFIX_LEN, addr)
    tx[WRITE_PREFIX_LEN:] = payload
    transfer(spi_fd, bytes(tx), SPEED_HZ)


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-frame-rst", output_values=0)
    spi_fd = os.open(SPIDEV, os.O_RDWR)

    print("== reset pulse, then the driver's 150 ms settle ==")
    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.01)
    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(RESET_DELAY_MS / 1000.0)

    print("\n== goodix_dev_confirm: write 0xAA x8 to 0x10000, read back ==")
    expect = bytes([DEV_CONFIRM_VAL] * 8)
    confirmed = False
    for attempt in range(1, 4):
        goodix_write(spi_fd, DEV_CONFIRM_ADDR, expect)
        rx = goodix_read(spi_fd, DEV_CONFIRM_ADDR, 8)
        status = "MATCH" if rx == expect else ("non-zero" if any(rx) else "all zero")
        print(f"  attempt {attempt}: rx={rx.hex()}  -> {status}")
        if rx == expect:
            confirmed = True
            break
        time.sleep(0.005)

    print("\n== register scan (16 bytes each) ==")
    any_data = False
    for addr, label in SCAN_ADDRS:
        rx = goodix_read(spi_fd, addr, 16)
        if any(rx):
            any_data = True
        print(f"  0x{addr:05X} {label:22s} -> {rx.hex()}")

    print("\n== verdict ==")
    if confirmed:
        print("  DEVICE CONFIRMED: it speaks the Goodix SPI register protocol")
        print("  -> a libfprint driver is straightforwardly reachable from here")
    elif any_data:
        print("  MISO carried data but the confirm pattern did not echo")
        print("  -> right framing family, wrong register map; worth scanning further")
    else:
        print("  still silent under correct Goodix framing")
        print("  -> the part very likely needs an authenticated/encrypted wake")
        print("  -> escalate to Phase 1: reverse the ASUS Windows driver")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
