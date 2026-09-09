#!/usr/bin/env python3
"""Calibrate FDT thresholds from a measured baseline, then test finger detect.

Why: arming FDT with the vendor's static DlCfg type-2 threshold values never
fires on this unit (20 s of touching produced one 0x0080 event and nothing
else). Those static values are a calibration *result* baked in from whatever
unit Goodix calibrated; every sensor needs its own.

Calibration, from docs/init-sequence.md 5.4 / 5.3 (Milan_update_allbase):
  1. run the inline type-0 config, then cmd C1 / A1 / C0 with the vendor's
     delays, and read 24 bytes at 0x00A2 = 12 big-endian baseline words
  2. post-process each word (0x18000ae34):
         w = ((w & 0xFFFE) * 0x80) + (w >> 1)
     which is ((w>>1) << 8) | (w>>1), the same threshold byte in both halves;
     indices 8 and 9 keep only the high byte, indices 10 and 11 are forced 0
  3. write the 12 results to registers 0x0084..0x009A (0x18000c764)
Then arm finger-down and watch, acknowledging every interrupt as the ISR does.

Confirmation that step 2 is right: applying it reproduces the shape of the
vendor's static table exactly - 0x0094/0x0096 high-byte-only, 0x0098/0x009A zero.
"""
import os
import select
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
WATCH = 20.0

FDT_REGS = [0x0084 + 2 * i for i in range(12)]   # 0x0084..0x009A
FDT_BASE_ADDR = 0x00A2

DLCFG_TYPE2 = [
    (0x00BA, 0x8001), (0x00CA, 0x0000), (0x0084, 0xC6C8), (0x0086, 0xC6CE),
    (0x0088, 0xC7BF), (0x008A, 0xCFC3), (0x008C, 0xC8C8), (0x008E, 0xC9C9),
    (0x0090, 0xBFBF), (0x0092, 0xC2C2), (0x0094, 0xC000), (0x0096, 0xC200),
    (0x0098, 0x0000), (0x009A, 0x0000), (0x00D2, 0x0000), (0x00D4, 0x0000),
    (0x00D6, 0x0000), (0x00D8, 0x0000), (0x0050, 0x0501), (0x00D0, 0x0000),
    (0x0070, 0x0000), (0x0072, 0x5678), (0x0074, 0x1234), (0x0026, 0x1200),
    (0x0012, 0x0403), (0x0020, 0x4010),
]

FDT_DOWN = [
    (0x00BA, 0x8001), (0x012A, 0x0082), (0x0022, 0x2001), (0x0024, 0x0014),
    (0x00CA, 0x0006), (0x0080, 0x0001), (0x005C, 0x0100), (0x0056, 0x2A02),
    (0x0058, 0x0005), (0x0082, 0x1580), (0x0066, 0x0200), (0x007C, 0x4401),
    (0x0020, 0x4010),
]

# 5.4 inline type-0 config, issued before the C1/A1/C0 base measurement.
BASE_READ_CFG = [
    (0x00BA, 0x8001), (0x012A, 0x0000), (0x0022, 0x2010), (0x0024, 0x0014),
    (0x0080, 0x0001), (0x005C, 0x0100), (0x0056, 0x2A02), (0x0058, 0x0005),
    (0x0082, 0x1580), (0x0066, 0x0200), (0x007C, 0x4400), (0x0020, 0x4010),
    (0x00D0, 0x0000), (0x0070, 0x0000), (0x0204, 0x0000), (0x012A, 0x0000),
    (0x0022, 0x2010),
]

STATUS_NAMES = {
    0x0002: "FDT FINGER DOWN",
    0x0008: "image frame ready",
    0x0010: "ESD event",
    0x0080: "state 0x0F",
    0x0200: "FDT FINGER UP",
    0x0400: "needs recalibration",
}


def reset_pulse(rst_fd):
    for value in (1, 0, 1):
        g.set_values(rst_fd, mask=1, bits=value)
        time.sleep(0.001)
    time.sleep(0.010)


def wake(spi_fd):
    for _ in range(6):
        gx.write_cmd(spi_fd, 0xC0)
        time.sleep(0.001)
        if gx.read16(spi_fd, 0x000E) == 0x0010:
            return True
    return False


def read_fdt_base(spi_fd):
    """docs/init-sequence.md 5.4: measure the untouched-platen baseline."""
    for addr, value in BASE_READ_CFG:
        gx.write16(spi_fd, addr, value)
    gx.write_cmd(spi_fd, 0xC1)
    time.sleep(0.001)
    gx.write_cmd(spi_fd, 0xA1)
    time.sleep(0.006)
    gx.write_cmd(spi_fd, 0xC0)
    time.sleep(0.001)
    raw = gx.read(spi_fd, FDT_BASE_ADDR, 24)
    return list(struct.unpack(">12H", raw))


def postprocess(words):
    """0x18000ae34: duplicate the threshold byte, special-case 8..11."""
    out = []
    for i, w in enumerate(words):
        if i in (10, 11):
            out.append(0x0000)
        elif i in (8, 9):
            out.append(((w & 0xFFFE) << 7) & 0xFFFF)
        else:
            out.append((((w & 0xFFFE) * 0x80) + (w >> 1)) & 0xFFFF)
    return out


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-cal-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-cal-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)

    print("== bring-up ==", flush=True)
    reset_pulse(rst_fd)
    gx.write16(spi_fd, 0x0124, 0x0500)
    gx.write16(spi_fd, 0x0204, 0x0000)
    gx.write_cmd(spi_fd, 0xC0)
    time.sleep(0.010)
    raw = gx.read(spi_fd, 0x0000, 4)
    chipid = (raw[2] << 24) | (raw[3] << 16) | (raw[0] << 8) | raw[1]
    print(f"  chipid 0x{chipid:08X}", flush=True)
    wake(spi_fd)
    if gx.read16(spi_fd, 0x0126) & 0x0400:
        for addr, value in DLCFG_TYPE2:
            gx.write16(spi_fd, addr, value)
    gx.write16(spi_fd, 0x0124, 0x00FF)

    print("\n== measure FDT baseline (KEEP THE SENSOR CLEAR) ==", flush=True)
    time.sleep(0.5)
    base1 = read_fdt_base(spi_fd)
    base2 = read_fdt_base(spi_fd)
    print("  pass 1: " + " ".join(f"{w:04X}" for w in base1), flush=True)
    print("  pass 2: " + " ".join(f"{w:04X}" for w in base2), flush=True)
    drift = max(abs(a - b) for a, b in zip(base1, base2))
    print(f"  max drift between passes: {drift}", flush=True)
    if all(w == 0 for w in base2):
        print("  BASELINE IS ALL ZERO - the measurement sequence did not work", flush=True)

    thresholds = postprocess(base2)
    print("  thresholds: " + " ".join(f"{w:04X}" for w in thresholds), flush=True)
    print("  vendor static:  C6C8 C6CE C7BF CFC3 C8C8 C9C9 BFBF C2C2 C000 C200 0000 0000",
          flush=True)

    print("\n== program 0x0084..0x009A and arm finger-down ==", flush=True)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    # Re-apply the calibrated thresholds: the FDT_DOWN table rewrites 0x0082
    # and friends but must not clobber the freshly measured channels.
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)

    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    while poller.poll(0):
        g.read_event(int_fd)
    gx.write_cmd(spi_fd, 0xC1)
    print("  armed", flush=True)

    print(f"\n>>> TOUCH AND RELEASE THE SENSOR REPEATEDLY FOR {WATCH:.0f} SECONDS <<<\n", flush=True)
    t0 = time.perf_counter()
    seen = {}
    edges = 0
    while time.perf_counter() - t0 < WATCH:
        if not poller.poll(50):
            continue
        g.read_event(int_fd)
        edges += 1
        st = gx.read16(spi_fd, 0x0126)
        masked = st & 0x07FF
        gx.write16(spi_fd, 0x0124, st)
        if masked not in seen:
            seen[masked] = 0
            print(f"  [{time.perf_counter()-t0:6.2f}s] NEW STATUS 0x{masked:04X}  "
                  f"{STATUS_NAMES.get(masked, 'unknown')}", flush=True)
        seen[masked] += 1

    print(f"\n== {edges} edges in {WATCH:.0f}s ==")
    for masked, count in sorted(seen.items(), key=lambda kv: -kv[1]):
        print(f"    0x{masked:04X}  x{count}  {STATUS_NAMES.get(masked, 'unknown')}")

    print("\n== verdict ==")
    if 0x0002 in seen:
        print("  CALIBRATION WORKS: finger-down detected. Port this to the C driver.")
    elif seen:
        print("  Still no 0x0002. Calibration ran but FDT does not trip; compare the")
        print("  measured baseline against the vendor static values above.")
    else:
        print("  No interrupts at all after arming.")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
