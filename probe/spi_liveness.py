#!/usr/bin/env python3
"""Liveness probe for the Goodix GXFP3200 on /dev/spidev0.0.

Parameters come from the ACPI _CRS of \\_SB.PCI0.SPI0.SPBA:
  SpiSerialBusV2(..., FourWireMode, 8 bits, 0x00493E00 Hz,
                 ClockPolarityLow, ClockPhaseFirst)  -> mode 0, 4.8 MHz
Goal: determine whether MISO carries anything other than a stuck rail.
"""
import array
import ctypes
import fcntl
import os
import struct
import sys

SPI_IOC_MAGIC = ord("k")
SPI_CPHA, SPI_CPOL = 0x01, 0x02


def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (SPI_IOC_MAGIC << 8) | nr


IOC_READ, IOC_WRITE = 2, 1
SPI_IOC_RD_MODE = _ioc(IOC_READ, 1, 1)
SPI_IOC_WR_MODE = _ioc(IOC_WRITE, 1, 1)
SPI_IOC_RD_BITS_PER_WORD = _ioc(IOC_READ, 3, 1)
SPI_IOC_WR_BITS_PER_WORD = _ioc(IOC_WRITE, 3, 1)
SPI_IOC_RD_MAX_SPEED_HZ = _ioc(IOC_READ, 4, 4)
SPI_IOC_WR_MAX_SPEED_HZ = _ioc(IOC_WRITE, 4, 4)


def spi_ioc_message(n):
    # struct spi_ioc_transfer is 32 bytes; the size field is the total payload
    return _ioc(IOC_WRITE, 0, 32 * n)


class SpiIocTransfer(ctypes.Structure):
    _fields_ = [
        ("tx_buf", ctypes.c_uint64),
        ("rx_buf", ctypes.c_uint64),
        ("len", ctypes.c_uint32),
        ("speed_hz", ctypes.c_uint32),
        ("delay_usecs", ctypes.c_uint16),
        ("bits_per_word", ctypes.c_uint8),
        ("cs_change", ctypes.c_uint8),
        ("tx_nbits", ctypes.c_uint8),
        ("rx_nbits", ctypes.c_uint8),
        ("word_delay_usecs", ctypes.c_uint8),
        ("pad", ctypes.c_uint8),
    ]


def transfer(fd, tx: bytes, speed_hz: int) -> bytes:
    tx_buf = ctypes.create_string_buffer(tx, len(tx))
    rx_buf = ctypes.create_string_buffer(len(tx))
    xfer = SpiIocTransfer(
        tx_buf=ctypes.addressof(tx_buf),
        rx_buf=ctypes.addressof(rx_buf),
        len=len(tx),
        speed_hz=speed_hz,
        delay_usecs=0,
        bits_per_word=8,
        cs_change=0,
    )
    fcntl.ioctl(fd, spi_ioc_message(1), xfer)
    return rx_buf.raw


def classify(rx: bytes) -> str:
    uniq = set(rx)
    if uniq == {0x00}:
        return "all zeros - MISO likely idle/grounded or device held in reset"
    if uniq == {0xFF}:
        return "all ones - MISO likely floating/pulled high, no response"
    return f"VARIED DATA ({len(uniq)} distinct bytes) - device is talking"


def main():
    dev = sys.argv[1] if len(sys.argv) > 1 else "/dev/spidev0.0"
    fd = os.open(dev, os.O_RDWR)
    try:
        mode = array.array("B", [0])
        fcntl.ioctl(fd, SPI_IOC_RD_MODE, mode, True)
        bits = array.array("B", [0])
        fcntl.ioctl(fd, SPI_IOC_RD_BITS_PER_WORD, bits, True)
        speed = array.array("I", [0])
        fcntl.ioctl(fd, SPI_IOC_RD_MAX_SPEED_HZ, speed, True)

        print(f"device        : {dev}")
        print(f"mode          : 0x{mode[0]:02x} (CPOL={bool(mode[0] & SPI_CPOL)}, CPHA={bool(mode[0] & SPI_CPHA)})")
        print(f"bits per word : {bits[0]}")
        print(f"max speed     : {speed[0]} Hz")

        # _CRS says mode 0; enforce it in case the kernel default differs.
        fcntl.ioctl(fd, SPI_IOC_WR_MODE, struct.pack("B", 0))
        hz = speed[0] or 4_800_000

        print("\n-- full-duplex reads (TX all 0x00) --")
        for n in (16, 64):
            rx = transfer(fd, b"\x00" * n, hz)
            print(f"  {n:3d}B rx: {rx.hex()}")
            print(f"       -> {classify(rx)}")

        print("\n-- full-duplex reads (TX all 0xff) --")
        rx = transfer(fd, b"\xff" * 16, hz)
        print(f"  16B rx: {rx.hex()}")
        print(f"       -> {classify(rx)}")
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
