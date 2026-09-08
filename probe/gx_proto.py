#!/usr/bin/env python3
"""Goodix Milan-F SPI primitives, as implemented by gfspi.dll.

Recovered from the UMDF driver, function at 0x18000f204:

    buf[0] = 0xF0                 ; write/address flag
    buf[1] = addr >> 8            ; 16-bit address, BIG ENDIAN
    buf[2] = addr & 0xff
    spi_write(buf, 3)             ; transaction 1: set the address pointer
    buf[0] = 0xF1                 ; read flag
    spi_read(tx=buf, txlen=1, rx=out, rxlen=len)   ; transaction 2: burst read

Two separate transactions, and crucially the address is 16-bit and travels in
the 0xF0 frame - it is NOT embedded in the 0xF1 frame. Earlier probing sent a
32-bit address inside the 0xF1 frame, so every read streamed from an address
pointer that had never been set, which is why the payload never varied.
"""
import ctypes
import fcntl
import os
import struct

SPI_IOC_MAGIC = ord("k")
IOC_READ, IOC_WRITE = 2, 1

WRITE_FLAG = 0xF0
READ_FLAG = 0xF1
DEFAULT_SPEED_HZ = 4_800_000


def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (SPI_IOC_MAGIC << 8) | nr

# The complete command-byte alphabet emitted by gfspi.dll via 0x18000f2e4.
KNOWN_COMMANDS = frozenset({0xA1, 0xC0, 0xC1, 0xC2, 0xC8, 0xCA})

SPI_IOC_WR_MODE = _ioc(IOC_WRITE, 1, 1)
SPI_IOC_RD_MAX_SPEED_HZ = _ioc(IOC_READ, 4, 4)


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


def spi_message(fd, segments, speed_hz=DEFAULT_SPEED_HZ):
    """segments: list of (tx_bytes|None, rx_len). One CS assertion for all.

    A segment is either transmit-only (tx, 0) or receive-only (None, n); the
    driver only ever needs those, since it uses IOCTL_SPB_EXECUTE_SEQUENCE and
    never SPB full duplex. Passing both is rejected rather than silently
    sizing the receive buffer from the transmit length.
    """
    for tx, rx_len in segments:
        if tx is not None and rx_len:
            raise ValueError("full-duplex segments are not supported; split them")
    n = len(segments)
    arr = (SpiIocTransfer * n)()
    keepalive = []
    for i, (tx, rx_len) in enumerate(segments):
        length = len(tx) if tx is not None else rx_len
        tx_buf = ctypes.create_string_buffer(bytes(tx), length) if tx is not None else None
        rx_buf = ctypes.create_string_buffer(length) if rx_len else None
        keepalive.append((tx_buf, rx_buf))
        arr[i].tx_buf = ctypes.addressof(tx_buf) if tx_buf else 0
        arr[i].rx_buf = ctypes.addressof(rx_buf) if rx_buf else 0
        arr[i].len = length
        arr[i].speed_hz = speed_hz
        arr[i].bits_per_word = 8
        arr[i].cs_change = 0
    fcntl.ioctl(fd, _ioc(IOC_WRITE, 0, ctypes.sizeof(SpiIocTransfer) * n), arr)
    return [rx.raw if rx else None for _, rx in keepalive]


def set_addr(fd, addr, speed_hz=DEFAULT_SPEED_HZ):
    """Transaction 1: point the chip's internal address register at addr."""
    frame = bytes([WRITE_FLAG, (addr >> 8) & 0xFF, addr & 0xFF])
    spi_message(fd, [(frame, 0)], speed_hz)


def read(fd, addr, length, speed_hz=DEFAULT_SPEED_HZ):
    """Set the address, then burst-read length bytes behind a single 0xF1."""
    set_addr(fd, addr, speed_hz)
    out = spi_message(fd, [(bytes([READ_FLAG]), 0), (None, length)], speed_hz)
    return out[1]


def read16(fd, addr, speed_hz=DEFAULT_SPEED_HZ):
    """gfspi.dll 0x18000f29c: two bytes combined big endian."""
    data = read(fd, addr, 2, speed_hz)
    return (data[0] << 8) | data[1]


def write16(fd, addr, value, speed_hz=DEFAULT_SPEED_HZ):
    """gfspi.dll 0x18000f320: single 7-byte frame, one CS assertion.

        F0 | addr_hi | addr_lo | 00 01 | val_hi | val_lo

    Bytes 3-4 are the literal 0x00 0x01 the driver always emits. Their meaning
    is UNPROVEN (audit docs/protocol-audit.md section 5): plausibly a count of
    16-bit registers, but the field is hard-coded at 0x18000f37b and never
    parameterised, so no multi-register write helper is offered here.
    """
    frame = bytes(
        [
            WRITE_FLAG,
            (addr >> 8) & 0xFF,
            addr & 0xFF,
            0x00,
            0x01,
            (value >> 8) & 0xFF,
            value & 0xFF,
        ]
    )
    spi_message(fd, [(frame, 0)], speed_hz)


def write_cmd(fd, cmd, speed_hz=DEFAULT_SPEED_HZ):
    """gfspi.dll 0x18000f2e4: bare 1-byte frame, its own CS, no F0/F1 prefix.

    This is the fourth and final frame shape the driver can emit, and it is
    what actually sequences the sensor. Observed alphabet, by call-site count:
    0xC0 (18), 0xC1 (9), 0xC8 (5), 0xC2 (4), 0xA1 (3), 0xCA (2).
    """
    if cmd not in KNOWN_COMMANDS:
        raise ValueError(
            f"0x{cmd:02X} is not a command byte gfspi.dll ever emits; "
            f"known: {sorted(hex(c) for c in KNOWN_COMMANDS)}"
        )
    spi_message(fd, [(bytes([cmd]), 0)], speed_hz)


def read_combined(fd, addr, length, speed_hz=DEFAULT_SPEED_HZ):
    """Variant: address frame and read frame inside one CS assertion."""
    frame = bytes([WRITE_FLAG, (addr >> 8) & 0xFF, addr & 0xFF])
    out = spi_message(
        fd, [(frame, 0), (bytes([READ_FLAG]), 0), (None, length)], speed_hz
    )
    return out[2]


def set_mode0(fd):
    fcntl.ioctl(fd, SPI_IOC_WR_MODE, struct.pack("B", 0))
