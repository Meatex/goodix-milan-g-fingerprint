#!/usr/bin/env python3
"""Minimal Linux GPIO v2 character-device uAPI binding (ctypes).

Used instead of the gpiod CLI because the probe needs to hold the reset line
high and watch the interrupt line inside one process, matching what the
eventual libfprint driver will do.

uAPI reference: include/uapi/linux/gpio.h
"""
import ctypes
import fcntl
import os

GPIO_MAX_NAME_SIZE = 32
GPIO_V2_LINES_MAX = 64
GPIO_V2_LINE_NUM_ATTRS_MAX = 10

# gpio_v2_line_flag
FLAG_USED = 1 << 0
FLAG_ACTIVE_LOW = 1 << 1
FLAG_INPUT = 1 << 2
FLAG_OUTPUT = 1 << 3
FLAG_EDGE_RISING = 1 << 4
FLAG_EDGE_FALLING = 1 << 5
FLAG_OPEN_DRAIN = 1 << 6
FLAG_OPEN_SOURCE = 1 << 7
FLAG_BIAS_PULL_UP = 1 << 8
FLAG_BIAS_PULL_DOWN = 1 << 9
FLAG_BIAS_DISABLED = 1 << 10

FLAG_NAMES = [
    (FLAG_USED, "used"),
    (FLAG_ACTIVE_LOW, "active-low"),
    (FLAG_INPUT, "input"),
    (FLAG_OUTPUT, "output"),
    (FLAG_EDGE_RISING, "edge-rising"),
    (FLAG_EDGE_FALLING, "edge-falling"),
    (FLAG_OPEN_DRAIN, "open-drain"),
    (FLAG_OPEN_SOURCE, "open-source"),
    (FLAG_BIAS_PULL_UP, "pull-up"),
    (FLAG_BIAS_PULL_DOWN, "pull-down"),
    (FLAG_BIAS_DISABLED, "bias-disabled"),
]

ATTR_ID_FLAGS = 1
ATTR_ID_OUTPUT_VALUES = 2

EVENT_RISING = 1
EVENT_FALLING = 2


class LineAttribute(ctypes.Structure):
    _pack_ = 8
    _fields_ = [("id", ctypes.c_uint32), ("padding", ctypes.c_uint32), ("value", ctypes.c_uint64)]


class LineConfigAttribute(ctypes.Structure):
    _pack_ = 8
    _fields_ = [("attr", LineAttribute), ("mask", ctypes.c_uint64)]


class LineConfig(ctypes.Structure):
    _pack_ = 8
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("num_attrs", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("attrs", LineConfigAttribute * GPIO_V2_LINE_NUM_ATTRS_MAX),
    ]


class LineRequest(ctypes.Structure):
    _pack_ = 8
    _fields_ = [
        ("offsets", ctypes.c_uint32 * GPIO_V2_LINES_MAX),
        ("consumer", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("config", LineConfig),
        ("num_lines", ctypes.c_uint32),
        ("event_buffer_size", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("fd", ctypes.c_int32),
    ]


class LineInfo(ctypes.Structure):
    _pack_ = 8
    _fields_ = [
        ("name", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("consumer", ctypes.c_char * GPIO_MAX_NAME_SIZE),
        ("offset", ctypes.c_uint32),
        ("num_attrs", ctypes.c_uint32),
        ("flags", ctypes.c_uint64),
        ("attrs", LineAttribute * GPIO_V2_LINE_NUM_ATTRS_MAX),
        ("padding", ctypes.c_uint32 * 4),
    ]


class LineValues(ctypes.Structure):
    _pack_ = 8
    _fields_ = [("bits", ctypes.c_uint64), ("mask", ctypes.c_uint64)]


class LineEvent(ctypes.Structure):
    _pack_ = 8
    _fields_ = [
        ("timestamp_ns", ctypes.c_uint64),
        ("id", ctypes.c_uint32),
        ("offset", ctypes.c_uint32),
        ("seqno", ctypes.c_uint32),
        ("line_seqno", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 6),
    ]


def _iowr(nr, size):
    return (3 << 30) | (size << 16) | (0xB4 << 8) | nr


GPIO_V2_GET_LINEINFO_IOCTL = _iowr(0x05, ctypes.sizeof(LineInfo))
GPIO_V2_GET_LINE_IOCTL = _iowr(0x07, ctypes.sizeof(LineRequest))
GPIO_V2_LINE_GET_VALUES_IOCTL = _iowr(0x0E, ctypes.sizeof(LineValues))
GPIO_V2_LINE_SET_VALUES_IOCTL = _iowr(0x0F, ctypes.sizeof(LineValues))


def decode_flags(flags: int) -> str:
    names = [name for bit, name in FLAG_NAMES if flags & bit]
    return ",".join(names) if names else "none"


def line_info(chip_fd: int, offset: int) -> LineInfo:
    info = LineInfo(offset=offset)
    fcntl.ioctl(chip_fd, GPIO_V2_GET_LINEINFO_IOCTL, info)
    return info


def request_lines(chip_fd: int, offsets, flags: int, consumer: str, output_values=None) -> int:
    req = LineRequest()
    for i, off in enumerate(offsets):
        req.offsets[i] = off
    req.num_lines = len(offsets)
    req.consumer = consumer.encode()[: GPIO_MAX_NAME_SIZE - 1]
    req.config.flags = flags
    req.event_buffer_size = 0
    if output_values is not None:
        req.config.num_attrs = 1
        req.config.attrs[0].attr.id = ATTR_ID_OUTPUT_VALUES
        req.config.attrs[0].attr.value = output_values
        req.config.attrs[0].mask = (1 << len(offsets)) - 1
    fcntl.ioctl(chip_fd, GPIO_V2_GET_LINE_IOCTL, req)
    if req.fd < 0:
        raise OSError("kernel returned invalid line fd")
    return req.fd


def set_values(line_fd: int, mask: int, bits: int) -> None:
    vals = LineValues(bits=bits, mask=mask)
    fcntl.ioctl(line_fd, GPIO_V2_LINE_SET_VALUES_IOCTL, vals)


def get_values(line_fd: int, mask: int) -> int:
    vals = LineValues(bits=0, mask=mask)
    fcntl.ioctl(line_fd, GPIO_V2_LINE_GET_VALUES_IOCTL, vals)
    return vals.bits


def read_event(line_fd: int) -> LineEvent:
    buf = os.read(line_fd, ctypes.sizeof(LineEvent))
    return LineEvent.from_buffer_copy(buf)
