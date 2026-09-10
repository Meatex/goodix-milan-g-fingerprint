#!/usr/bin/env python3
"""Capture one image frame from the Goodix Milan-G sensor.

Sequence recovered from gfspi.dll; see docs/capture-sequence.md section 6 and
docs/init-sequence.md section 7. Every register here is one the Windows driver
itself writes, in the order it writes them.

Chip identity: register 0x0000 folds to chipid = (b2<<24)|(b3<<16)|(b0<<8)|b1.
Live bytes 08 a4 00 22 -> 0x002208a4 -> (>>8) 0x2208 -> sensorType 2 = Milan G,
geometry 176x54, wire frame 17956 = 17952 payload + 4 byte CRC-32/MPEG-2.

Output: a PGM and a PNG of the captured frame, plus the raw wire bytes.
"""
import os
import select
import struct
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
OUTDIR = "/home/skinny/Projects/fingerprint/phase1"

# Geometry table 0x18002ecd0 row 2 (Milan G).
H = 176            # lines on the wire
W = 54             # pixels per line
FRAME_LEN = 17956  # payload + CRC
PAYLOAD = 17952
ROW_STRIDE = 102   # 17952 / 176
ROW_USED = 82      # first 82 bytes of each row carry pixels, 20 are padding

IMAGE_ADDR = 0xAAAA  # burst-read pseudo-address, gfspi.dll 18000c0b4

# Milan G mode-5 (capture) table, .data 0x18003f1f0, written one write16 at a time.
MODE5_TABLE = [
    (0x012A, 0x0008),
    (0x005C, 0x0080),
    (0x0052, 0x0008),
    (0x0054, 0x0100),
    (0x0066, 0x0200),
    (0x007C, 0x4401),
    (0x0228, 0x0000),
    (0x0070, 0x0001),  # scrambler enable
    (0x0072, 0x5678),  # key low
    (0x0074, 0x1234),  # key high
]

# Milan G DlCfg type-2 ("idle"/recalibration) table, .data VA 0x18003f2d0,
# file offset 0x3e0d0, 26 entries of (u16 addr, u16 val) little-endian.
# wake() must write this whenever reg 0x0126 has bit 0x0400 set, which it does
# on this unit (live dump: 0x0126 = 0x0400). Decode cross-checks against the
# capture table: both give 0x0072=0x5678 / 0x0074=0x1234.
DLCFG_TYPE2 = [
    (0x00BA, 0x8001), (0x00CA, 0x0000), (0x0084, 0xC6C8), (0x0086, 0xC6CE),
    (0x0088, 0xC7BF), (0x008A, 0xCFC3), (0x008C, 0xC8C8), (0x008E, 0xC9C9),
    (0x0090, 0xBFBF), (0x0092, 0xC2C2), (0x0094, 0xC000), (0x0096, 0xC200),
    (0x0098, 0x0000), (0x009A, 0x0000), (0x00D2, 0x0000), (0x00D4, 0x0000),
    (0x00D6, 0x0000), (0x00D8, 0x0000), (0x0050, 0x0501), (0x00D0, 0x0000),
    (0x0070, 0x0000), (0x0072, 0x5678), (0x0074, 0x1234), (0x0026, 0x1200),
    (0x0012, 0x0403), (0x0020, 0x4010),
]


def log(msg):
    print(msg, flush=True)


def reset_pulse(rst_fd):
    """device_enable 0x180005a2c: 1 / 0 / 1 with 1 ms each, then settle."""
    for value in (1, 0, 1):
        g.set_values(rst_fd, mask=1, bits=value)
        time.sleep(0.001)
    time.sleep(0.010)


def device_enable(spi_fd, rst_fd):
    reset_pulse(rst_fd)
    gx.write16(spi_fd, 0x0124, 0x0500)
    gx.write16(spi_fd, 0x0204, 0x0000)
    gx.write_cmd(spi_fd, 0xC0)
    time.sleep(0.010)
    for attempt in range(6):
        raw = gx.read(spi_fd, 0x0000, 4)
        chipid = (raw[2] << 24) | (raw[3] << 16) | (raw[0] << 8) | raw[1]
        if chipid:
            log(f"  chip id bytes {raw.hex()} -> 0x{chipid:08X} -> family 0x{chipid >> 8:04X}")
            return chipid
    raise RuntimeError("no chip id after 6 attempts")


def wake(spi_fd):
    """Milan G wake-to-idle 0x18000c39c."""
    for attempt in range(6):
        gx.write_cmd(spi_fd, 0xC0)
        time.sleep(0.001)
        if gx.read16(spi_fd, 0x000E) == 0x0010:
            log(f"  awake after {attempt + 1} attempt(s) (reg 0x0E == 0x0010)")
            break
    else:
        log("  WARNING: reg 0x0E never read 0x0010; continuing anyway")
    status = gx.read16(spi_fd, 0x0126)
    log(f"  interrupt status 0x0126 = 0x{status:04X}")
    # 0x18000c41c: bit 0x0400 means a recalibration is due after wake. It is set
    # on this unit, so the vendor driver always takes this branch here. The
    # driver additionally reprograms 0x0084..0x009A from its runtime FDT table,
    # but this table already writes those twelve registers, and FDT thresholds
    # only affect finger detection, not raw frame capture.
    if status & 0x0400:
        log(f"  0x0400 set -> writing DlCfg type-2 ({len(DLCFG_TYPE2)} registers)")
        for addr, value in DLCFG_TYPE2:
            gx.write16(spi_fd, addr, value)
    gx.write16(spi_fd, 0x0124, 0x00FF)
    return status


def crc32_mpeg2(data):
    """poly 0x04C11DB7, init 0xFFFFFFFF, MSB first, no reflection, no final xor."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def check_crc(frame):
    """Trailing 4 bytes are two big-endian 16-bit halves, low half first."""
    n = PAYLOAD
    expected = (frame[n + 2] << 24) | (frame[n + 3] << 16) | (frame[n] << 8) | frame[n + 1]
    computed = crc32_mpeg2(frame[:n])
    return computed == expected, computed, expected


def unpack12(frame):
    """Unpacker 0x18000a9fc: 6 bytes -> 4 pixels, 4-byte tail -> 2 pixels."""
    pixels = []
    for line in range(H):
        row = frame[line * ROW_STRIDE: line * ROW_STRIDE + ROW_USED]
        out = []
        pos = 0
        while len(out) < W:
            if W - len(out) == 2:
                b0, b1, _b2, b3 = row[pos:pos + 4]
                out.append(((b0 & 0x0F) << 8) | b1)
                out.append((b3 << 4) | (b0 >> 4))
                pos += 4
            else:
                b0, b1, b2, b3, b4, b5 = row[pos:pos + 6]
                out.append(((b0 & 0x0F) << 8) | b1)
                out.append((b3 << 4) | (b0 >> 4))
                out.append(((b5 & 0x0F) << 8) | b2)
                out.append((b4 << 4) | (b5 >> 4))
                pos += 6
        pixels.extend(out[:W])
    return pixels


def transpose(pixels):
    """Milan_ReadRawData 18000c242: out[x*H + y] = img[y*W + x] -> 54 rows of 176."""
    return [pixels[y * W + x] for x in range(W) for y in range(H)]


def write_pgm(path, pixels, width, height):
    with open(path, "wb") as fh:
        fh.write(b"P5\n%d %d\n255\n" % (width, height))
        fh.write(bytes(p >> 4 for p in pixels))


def write_png(path, pixels, width, height):
    """Minimal 8-bit greyscale PNG; avoids a Pillow dependency."""
    rows = b"".join(
        b"\x00" + bytes(p >> 4 for p in pixels[y * width:(y + 1) * width])
        for y in range(height)
    )

    def chunk(tag, payload):
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows, 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)


def capture_once(spi_fd, int_fd, scramble, overrides=None):
    """overrides: {addr: value} applied after the mode-5 table.

    The table is rewritten on every capture, so anything set beforehand is
    lost. Callers that need to vary a capture register - the gain at 0x005C,
    for instance - must have it applied here, after the table and before the
    trigger, which is also where the vendor applies its OTP gain override
    (Milan_ReadImage, 0x18000bbe8).
    """
    log("\n-- arming capture (mode-5 table) --")
    for addr, value in MODE5_TABLE:
        if addr == 0x0070 and not scramble:
            value = 0x0000  # disable the on-chip scrambler so no LFSR is needed
        gx.write16(spi_fd, addr, value)
    for addr, value in (overrides or {}).items():
        log(f"  override 0x{addr:04X} = 0x{value:04X}")
        gx.write16(spi_fd, addr, value)
    gx.write16(spi_fd, 0x0066, 0x0200)

    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    while poller.poll(0):
        g.read_event(int_fd)

    gx.write_cmd(spi_fd, 0xC2)
    time.sleep(0.001)
    log("-- firing frame (0x0054 = 0x0110) --")
    gx.write16(spi_fd, 0x0054, 0x0110)

    deadline = time.time() + 2.0
    edges = 0
    while time.time() < deadline:
        if poller.poll(200):
            g.read_event(int_fd)
            edges += 1
            status = gx.read16(spi_fd, 0x0126)
            if (status & 0x07FF) == 0x0008:
                log(f"  frame-ready interrupt after {edges} edge(s), status 0x{status:04X}")
                gx.write16(spi_fd, 0x0124, status)
                break
    else:
        status = gx.read16(spi_fd, 0x0126)
        log(f"  TIMEOUT waiting for frame-ready; {edges} edges, status 0x{status:04X}")
        if (status & 0x07FF) != 0x0008:
            return None

    log(f"-- burst-reading {FRAME_LEN} bytes from 0x{IMAGE_ADDR:04X} --")
    return gx.read(spi_fd, IMAGE_ADDR, FRAME_LEN)


def main():
    scramble = "--scramble" in sys.argv
    os.makedirs(OUTDIR, exist_ok=True)

    bufsiz = int(open("/sys/module/spidev/parameters/bufsiz").read())
    if bufsiz < FRAME_LEN + 8:
        raise SystemExit(f"spidev bufsiz {bufsiz} too small; reload with bufsiz=65536")

    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-cap-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-cap-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)

    try:
        log("-- device_enable --")
        chipid = device_enable(spi_fd, rst_fd)
        family = chipid >> 8
        log(f"  family 0x{family:04X} = " + {0x2202: "Milan F", 0x2207: "Milan E", 0x2208: "Milan G"}.get(family, "UNKNOWN"))
        if family != 0x2208:
            log("  WARNING: this script implements the Milan G path only")

        log("-- wake --")
        wake(spi_fd)

        frame = capture_once(spi_fd, int_fd, scramble)
        if frame is None:
            log("\nno frame; nothing to decode")
            return

        raw_path = os.path.join(OUTDIR, "frame-raw.bin")
        with open(raw_path, "wb") as fh:
            fh.write(frame)
        nonzero = sum(1 for b in frame if b)
        log(f"  got {len(frame)} bytes, {nonzero} non-zero, saved {raw_path}")
        log(f"  first 32: {frame[:32].hex()}")

        ok, computed, expected = check_crc(frame)
        log(f"  CRC-32/MPEG-2 computed 0x{computed:08X} expected 0x{expected:08X} -> {'OK' if ok else 'MISMATCH'}")

        pixels = transpose(unpack12(frame))
        lo, hi = min(pixels), max(pixels)
        mean = sum(pixels) / len(pixels)
        log(f"  {len(pixels)} pixels, min {lo}, max {hi}, mean {mean:.1f}")

        write_pgm(os.path.join(OUTDIR, "frame.pgm"), pixels, H, W)
        write_png(os.path.join(OUTDIR, "frame.png"), pixels, H, W)
        log(f"  wrote {OUTDIR}/frame.pgm and frame.png ({H}x{W})")

        if hi == lo:
            log("\n  image is flat - sensor returned a constant, not a real capture")
        else:
            log("\n  IMAGE HAS CONTRAST - this is real sensor data")
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)


if __name__ == "__main__":
    main()
