#!/usr/bin/env python3
"""Capture the same finger with the scrambler off and on, and compare.

Why
---
docs/capture-diff.md established that our mode-5 capture table matches the
vendor's byte-for-byte and order-for-order, with exactly one deliberate
exception: register 0x0070. The vendor writes 0x0001 (scrambler on, key
0x12345678 in 0x0072/0x0074) for every real fingerprint capture; we force
0x0000.

The descramble at 0x18000707c is a position-preserving XOR stream cipher, so
in principle disabling it should change only the wire encoding, not the
pixels. But the vendor binary never captures a finger image with 0x0070=0 -
the only table that clears it is the nav table (0x18003f218) - so the exact
combination our driver runs is one the vendor never exercises, and nothing in
either binary rules out 0x0070 also gating something in acquisition.

This settles it by measurement rather than argument: capture with the
scrambler off, then on with host-side descrambling, and compare CRC validity
and image statistics. If the two agree pixel-for-pixel, the scrambler is pure
encoding and our capture is vendor-equivalent. If they differ, we have been
capturing degraded images all along.
"""

import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import (
    capture_once, check_crc, crc32_mpeg2, device_enable, transpose, unpack12,
    wake,
)
from descramble import descramble
from fdt_calib import DLCFG_TYPE2

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
OUTDIR = "/home/skinny/Projects/fingerprint/phase8"

SCRAMBLE_KEY = 0x12345678
PAYLOAD = 17952


def stats(frame):
    px = transpose(unpack12(frame))
    s = sorted(px)
    n = len(s)
    lo, hi = s[n // 20], s[n - n // 20]
    acc = cnt = 0
    w = 176
    for row in range(len(px) // w):
        base = row * w
        for i in range(base, base + w - 1):
            acc += abs(px[i] - px[i + 1])
            cnt += 1
    return hi - lo, s[n // 2], acc / cnt if cnt else 0.0


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-scr-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-scr-int",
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

        print("\n  >>> PRESS AND HOLD, AND KEEP STILL <<<\n", flush=True)
        time.sleep(3.0)

        # A: scrambler off, exactly what our driver does today.
        off = capture_once(spi_fd, int_fd, scramble=False)
        ok_off = check_crc(off)[0] if off else False
        print(f"  scrambler OFF : CRC {'ok' if ok_off else 'BAD'}", flush=True)

        # B: scrambler on, the vendor's own configuration. capture_once writes
        # 0x0070 = 0x0001 from the table when scramble is true; the key
        # registers go with it.
        on = capture_once(spi_fd, int_fd, scramble=True,
                          overrides={0x0072: SCRAMBLE_KEY & 0xFFFF,
                                     0x0074: (SCRAMBLE_KEY >> 16) & 0xFFFF})
        if not on:
            print("  scrambler ON  : no frame", flush=True)
            return 1

        raw_crc = check_crc(on)[0]
        # The CRC is computed by the chip over the payload it transmits, so on
        # a scrambled frame it validates the SCRAMBLED bytes.
        plain = descramble(on[:PAYLOAD], SCRAMBLE_KEY) + on[PAYLOAD:]
        plain_crc = crc32_mpeg2(plain[:PAYLOAD])
        stamped = bytearray(plain)
        stamped[PAYLOAD] = (plain_crc >> 8) & 0xFF
        stamped[PAYLOAD + 1] = plain_crc & 0xFF
        stamped[PAYLOAD + 2] = (plain_crc >> 24) & 0xFF
        stamped[PAYLOAD + 3] = (plain_crc >> 16) & 0xFF
        plain = bytes(stamped)

        print(f"  scrambler ON  : CRC over received bytes "
              f"{'ok' if raw_crc else 'BAD'}", flush=True)

        if off:
            with open(os.path.join(OUTDIR, "scrambler-off.bin"), "wb") as fh:
                fh.write(off)
        with open(os.path.join(OUTDIR, "scrambler-on-raw.bin"), "wb") as fh:
            fh.write(on)
        with open(os.path.join(OUTDIR, "scrambler-on-plain.bin"), "wb") as fh:
            fh.write(plain)

        print("\n  {:<22} {:>7} {:>7} {:>11}".format(
            "", "spread", "median", "modulation"), flush=True)
        if off:
            a, b, c = stats(off)
            print(f"  {'scrambler off':<22} {a:7d} {b:7d} {c:11.1f}", flush=True)
        a, b, c = stats(on)
        print(f"  {'scrambler on, raw':<22} {a:7d} {b:7d} {c:11.1f}", flush=True)
        a, b, c = stats(plain)
        print(f"  {'scrambler on, descr.':<22} {a:7d} {b:7d} {c:11.1f}", flush=True)

        print("\n== verdict ==", flush=True)
        if off and plain[:PAYLOAD] == off[:PAYLOAD]:
            print("  Descrambled frame is byte-identical to the unscrambled one.")
            print("  0x0070 is pure wire encoding; our capture is equivalent.")
        else:
            a_off = stats(off)[2] if off else 0
            a_on = stats(plain)[2]
            print("  Frames differ. Two fingers are never identical, so compare")
            print(f"  modulation: off {a_off:.1f} vs descrambled {a_on:.1f}.")
            if a_on > a_off * 1.15:
                print("  Descrambled is materially better: the scrambler setting")
                print("  affects acquisition, and our driver should enable it.")
            elif abs(a_on - a_off) / max(a_off, 1) < 0.15:
                print("  Comparable quality; the difference is most likely the")
                print("  finger moving between the two captures.")
            else:
                print("  Descrambled is worse; check the keystream before")
                print("  concluding anything about acquisition.")
        print(f"\n  Frames in {OUTDIR}", flush=True)
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
