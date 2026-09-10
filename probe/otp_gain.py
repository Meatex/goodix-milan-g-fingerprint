#!/usr/bin/env python3
"""Read this chip's OTP, derive its calibrated gain, and sweep 0x005C.

Why
---
Our images yield 3 NBIS minutiae where bozorth3 needs about 20, and three
theories have now been killed by measurement: dynamic range (full stretch
changed nothing), the DAC at 0x0220 (1.07x, and docs/image-pipeline.md then
showed 0x0220 is not in the capture path at all), and background subtraction
(the vendor never subtracts its base image from the delivered frame).

What is left is gain, and there we have a real gap.  Per
docs/image-pipeline.md section 6, register 0x005C is the integration/gain word,
and Milan_ReadImage overrides the table value with an OTP-derived, per-chip
calibrated number at 0x18000bbe8 whenever the OTP gain global is non-zero:

    gain  = ((t >> 4) + 1) << 4                     ; 18000b221, t = otp[0x16]
    fdtth = ((t & 0x0F) + 2) * 0x6400 / gain / 24   ; 18000b229..18000b250

We have never read the OTP.  We run whatever the table happens to write -
0x0080 in the probe path, 0x0100 in the driver - on a part that may want
something quite different.

So: read the OTP with the vendor's own wire sequence, validate it the way the
vendor does, compute the calibrated gain, then sweep 0x005C across a wide range
and measure ridge modulation at each setting.  Frames are saved so the real
minutiae count can be taken afterwards.
"""

import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import (
    MODE5_TABLE, capture_once, check_crc, device_enable, transpose, unpack12,
    wake,
)
from fdt_calib import DLCFG_TYPE2

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
GAIN_REG = 0x005C
OUTDIR = "/home/skinny/Projects/fingerprint/phase5"

# Gains to try. The two values our own code currently uses, the OTP-derived
# one, and a wide spread either side so the shape of the response is visible
# rather than three isolated points.
SWEEP = [0x0010, 0x0020, 0x0040, 0x0060, 0x0080, 0x00A0, 0x00C0, 0x0100,
         0x0140, 0x0180, 0x0200, 0x0300, 0x0400]

CRC8_POLY = 0x07


def crc8(data):
    """0x1800017e0: poly 0x07, init 0x00, final complement."""
    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ CRC8_POLY) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return (~crc) & 0xFF


def read_otp_byte(spi_fd, word_index, byte_index):
    """0x18000bf58, one byte per call."""
    gx.write16(spi_fd, 0x0102, 0x0020)
    gx.write16(spi_fd, 0x0104, word_index)
    gx.write16(spi_fd, 0x0102, 0x0021)
    gx.write16(spi_fd, 0x0102, 0x0020)
    gx.write16(spi_fd, 0x0104, (byte_index << 8) & 0xFFFF)
    gx.write16(spi_fd, 0x0102, 0x0022)
    gx.write16(spi_fd, 0x0102, 0x0020)
    return gx.read16(spi_fd, 0x0106) & 0xFF


def read_otp(spi_fd):
    """Milan_GetSensorOTP, chip copy only - we have no goodix.dat."""
    return [read_otp_byte(spi_fd, i >> 2, i & 3) for i in range(32)]


def otp_valid(otp):
    """0x180006f1c. Returns (valid, description)."""
    blank_idx = [0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x1E]
    if all(otp[i] == 0 for i in blank_idx):
        return True, "blank OTP (accepted by the vendor as valid)"

    body = otp[0x00:0x14]
    want = otp[0x1E]

    s = (sum(body) + otp[0x1D] + otp[0x1F]) & 0xFF
    if s == want:
        return True, "checksum 1 (additive)"
    if crc8(body + [otp[0x1D], otp[0x1F]]) == want:
        return True, "checksum 2 (crc8, 22 bytes)"
    if otp[0x1C] == 0xC0:
        if crc8(body + [otp[0x1C], otp[0x1D], otp[0x1F]]) == want:
            return True, "checksum 3 (crc8, 23 bytes)"
    elif crc8(body + [otp[0x1A], otp[0x1B], otp[0x1C], otp[0x1D], otp[0x1F]]) == want:
        return True, "checksum 4 (crc8, 25 bytes)"
    return False, "no checksum matched"


def derive_gain(otp):
    """18000b221 / 18000b229..18000b250, from otp[0x16]."""
    t = otp[0x16]
    if t == 0:
        return 0, 0, t
    gain = ((t >> 4) + 1) << 4
    fdtth = ((t & 0x0F) + 2) * 0x6400 // gain // 24
    return gain, fdtth, t


def frame_stats(frame):
    px = transpose(unpack12(frame))
    s = sorted(px)
    n = len(s)
    spread = s[int(n * 0.98)] - s[int(n * 0.02)]
    w = 176
    acc = cnt = 0
    for row in range(len(px) // w):
        base = row * w
        for i in range(base, base + w - 1):
            acc += abs(px[i] - px[i + 1])
            cnt += 1
    return spread, s[n // 2], acc / cnt if cnt else 0.0


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-otp-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-otp-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)

    try:
        print("== bring-up ==", flush=True)
        device_enable(spi_fd, rst_fd)
        wake(spi_fd)
        if gx.read16(spi_fd, 0x0126) & 0x0400:
            for addr, value in DLCFG_TYPE2:
                gx.write16(spi_fd, addr, value)
        gx.write16(spi_fd, 0x0124, 0x00FF)

        print("\n== OTP ==", flush=True)
        otp = read_otp(spi_fd)
        print("  " + " ".join(f"{b:02X}" for b in otp), flush=True)
        valid, why = otp_valid(otp)
        print(f"  validity: {'OK' if valid else 'INVALID'} - {why}", flush=True)

        gain, fdtth, t = derive_gain(otp)
        print(f"  otp[0x16] = 0x{t:02X}", flush=True)
        if gain:
            print(f"  derived gain  = 0x{gain:04X}  (this is what 0x005C should be)",
                  flush=True)
            print(f"  derived fdtth = 0x{fdtth:02X}", flush=True)
        else:
            print("  OTP gain is zero: the vendor falls back to fdtth=0x15, gain=0x80",
                  flush=True)
            gain = 0x80

        sweep = sorted(set(SWEEP) | {gain})

        print("\n  >>> PRESS AND HOLD, AND KEEP STILL FOR THE WHOLE SWEEP <<<\n",
              flush=True)
        time.sleep(3.0)

        results = []
        print(f"  {'0x005C':>7}  {'spread':>7}  {'median':>7}  {'modulation':>10}",
              flush=True)
        for value in sweep:
            frame = capture_once(spi_fd, int_fd, scramble=False,
                                 overrides={GAIN_REG: value})
            if frame is None or not check_crc(frame):
                print(f"  0x{value:04X}   capture failed / bad CRC", flush=True)
                continue
            spread, median, modulation = frame_stats(frame)
            path = os.path.join(OUTDIR, f"gain-{value:04X}.bin")
            with open(path, "wb") as fh:
                fh.write(frame)
            tag = "  <- OTP" if value == gain else ""
            results.append((modulation, value, spread))
            print(f"  0x{value:04X}  {spread:7d}  {median:7d}  {modulation:10.1f}{tag}",
                  flush=True)

        if not results:
            print("\n  No frames captured - was the finger on the sensor?")
            return

        results.sort(reverse=True)
        print("\n== verdict ==")
        print(f"  best modulation {results[0][0]:.1f} at 0x005C = 0x{results[0][1]:04X}"
              f" (spread {results[0][2]})")
        print(f"\n  Frames in {OUTDIR}. The number that matters is minutiae:")
        print(f"    tools/img_match {OUTDIR}/gain-*.bin")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
