#!/usr/bin/env python3
"""
decode_frame.py -- standalone Goodix Milan-G wire-frame decoder.

Implemented independently from the protocol spec (docs/capture-sequence.md,
docs/protocol-audit.md), NOT by importing or copying from probe/gx_proto.py
or probe/capture_image.py. The point of this independence is to be able to
catch a shared transcription mistake: if this file and the C driver
(libfprint/libfprint/drivers/goodixspi*.c) were both copied from the same
source, a bug in that source would be invisible to a comparison between them.
This file re-derives everything from the wire-format facts only.

Wire-format facts (see docs/protocol-audit.md, docs/capture-sequence.md):

  * A raw frame is exactly 17956 bytes: 17952 bytes of payload followed by a
    4-byte CRC.

  * The CRC is CRC-32/MPEG-2 (poly 0x04C11DB7, init 0xFFFFFFFF, MSB-first,
    no reflection, no final XOR) computed over the first 17952 bytes.
    The stored value is packed as two big-endian 16-bit halves, low half
    first: stored = (b[n+2]<<24)|(b[n+3]<<16)|(b[n+0]<<8)|b[n+1], n = 17952.

  * The image is 176 lines (H) x 54 pixels/line (W) = 9504 pixels.
    17952 / 176 = 102 bytes per line, of which only the first 82 bytes carry
    pixel data (the remaining 20 bytes/line are padding and are discarded).

  * Of the 82 data bytes per line: 13 groups of 6 bytes each yield 4 pixels
    (12-bit values), for 52 pixels, and a final 4-byte tail yields 2 more
    pixels, totalling 54 pixels/line.

        6 bytes b0..b5 -> 4 pixels:
            p0 = ((b0 & 0x0F) << 8) | b1
            p1 = (b3 << 4)          | (b0 >> 4)
            p2 = ((b5 & 0x0F) << 8) | b2
            p3 = (b4 << 4)          | (b5 >> 4)

        final 4 bytes b0..b3 -> 2 pixels (b2 of the tail is unused):
            p0 = ((b0 & 0x0F) << 8) | b1
            p1 = (b3 << 4)          | (b0 >> 4)

  * This yields an intermediate image img[y*54 + x], y in [0,176), x in
    [0,54). The delivered image is the transpose:

        out[x*176 + y] = img[y*54 + x],   x in [0,54), y in [0,176)

    i.e. 54 rows of 176 pixels each (width=176, height=54), 12-bit values
    stored in 16-bit cells.

  * The on-chip scrambler was disabled for this capture (register 0x0070
    written 0x0000), so no LFSR descrambling step is implemented or needed
    here.

Output "out" array order used throughout this tool (and documented in
expected-frame.json): out[x*176 + y] flattened in that same linear order,
i.e. 54 rows (x = 0..53) of 176 columns (y = 0..175) each, row-major, each
sample a little-endian uint16.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

FRAME_LEN = 17956
PAYLOAD_LEN = 17952
CRC_LEN = 4
H = 176          # lines per frame (wire order)
ROW_STRIDE = 102  # bytes per line on the wire
DATA_BYTES = 82   # of which this many carry pixel data
W = 54            # pixels per line after unpacking
PIXEL_COUNT = H * W
CRC32_MPEG2_POLY = 0x04C11DB7
CRC32_MPEG2_INIT = 0xFFFFFFFF


def crc32_mpeg2(buf: bytes) -> int:
    """CRC-32/MPEG-2: poly 0x04C11DB7, init 0xFFFFFFFF, MSB-first,
    no reflection, no final XOR."""
    crc = CRC32_MPEG2_INIT
    for byte in buf:
        crc ^= (byte << 24) & 0xFFFFFFFF
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ CRC32_MPEG2_POLY) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
    return crc & 0xFFFFFFFF


def stored_crc(data: bytes, n: int = PAYLOAD_LEN) -> int:
    """Unpack the trailing CRC as two big-endian 16-bit halves, low half
    first: (b[n+2]<<24)|(b[n+3]<<16)|(b[n+0]<<8)|b[n+1]."""
    return (data[n + 2] << 24) | (data[n + 3] << 16) | (data[n] << 8) | data[n + 1]


def unpack_lines(payload: bytes):
    """Unpack the 176x54 intermediate image img[y*54+x] from the raw
    17952-byte payload, per the 6-bytes->4-pixels / 4-bytes->2-pixels
    scheme described above."""
    img = [0] * (H * W)
    for y in range(H):
        line_off = y * ROW_STRIDE
        line = payload[line_off:line_off + DATA_BYTES]
        if len(line) != DATA_BYTES:
            raise ValueError(f"short line at y={y}: got {len(line)} bytes, need {DATA_BYTES}")
        x = 0
        base = y * W
        for g in range(13):
            o = g * 6
            b0, b1, b2, b3, b4, b5 = line[o], line[o + 1], line[o + 2], line[o + 3], line[o + 4], line[o + 5]
            img[base + x] = ((b0 & 0x0F) << 8) | b1
            x += 1
            img[base + x] = (b3 << 4) | (b0 >> 4)
            x += 1
            img[base + x] = ((b5 & 0x0F) << 8) | b2
            x += 1
            img[base + x] = (b4 << 4) | (b5 >> 4)
            x += 1
        tb0, tb1, tb2, tb3 = line[78], line[79], line[80], line[81]
        img[base + x] = ((tb0 & 0x0F) << 8) | tb1
        x += 1
        img[base + x] = (tb3 << 4) | (tb0 >> 4)
        x += 1
        assert x == W
    return img


def transpose(img):
    """out[x*176 + y] = img[y*54 + x]."""
    out = [0] * (W * H)
    for x in range(W):
        col_base = x * H
        for y in range(H):
            out[col_base + y] = img[y * W + x]
    return out


class DecodedFrame:
    __slots__ = ("out", "computed_crc", "stored_crc", "crc_ok")

    def __init__(self, out, computed_crc, stored_crc_, crc_ok):
        self.out = out
        self.computed_crc = computed_crc
        self.stored_crc = stored_crc_
        self.crc_ok = crc_ok


def decode_frame(data: bytes) -> DecodedFrame:
    if len(data) != FRAME_LEN:
        raise ValueError(f"expected {FRAME_LEN}-byte frame, got {len(data)} bytes")
    payload = data[:PAYLOAD_LEN]
    computed = crc32_mpeg2(payload)
    stored = stored_crc(data)
    img = unpack_lines(payload)
    out = transpose(img)
    return DecodedFrame(out, computed, stored, computed == stored)


def pixel_stats(out):
    n = len(out)
    mn = min(out)
    mx = max(out)
    mean = sum(out) / n
    nonzero = sum(1 for v in out if v != 0)
    return {"count": n, "min": mn, "max": mx, "mean": mean, "nonzero": nonzero}


def u16_bytes_le(out) -> bytes:
    return struct.pack(f"<{len(out)}H", *out)


def write_pgm_file(path: Path, out, width: int = H, height: int = W, maxval: int = 4095):
    """Write a 16-bit binary PGM (P5). Per the netpbm spec, maxval > 255
    means 2 bytes/sample, big-endian. width=176 (H, pixels/row),
    height=54 (W, rows), matching the transposed 'out' layout directly:
    out[row*176 + col] for row in [0,54), col in [0,176)."""
    if len(out) != width * height:
        raise ValueError(f"pixel count {len(out)} != width*height {width * height}")
    header = f"P5\n{width} {height}\n{maxval}\n".encode("ascii")
    body = bytearray(2 * len(out))
    for i, v in enumerate(out):
        v = min(v, maxval)
        body[2 * i] = (v >> 8) & 0xFF
        body[2 * i + 1] = v & 0xFF
    with open(path, "wb") as f:
        f.write(header)
        f.write(body)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Decode a raw Goodix Milan-G wire frame.")
    ap.add_argument("frame", type=Path, help="path to a 17956-byte raw frame file")
    ap.add_argument("--pgm", type=Path, default=None,
                     help="output PGM path (default: tools/<frame_stem>.pgm, "
                          "confined to the tools/ directory regardless of cwd)")
    ap.add_argument("--dump", type=Path, default=None,
                     help="also write the decoded pixel array as raw little-endian "
                          "uint16 values, 9504 samples, in out[x*176+y] order")
    ap.add_argument("--no-pgm", action="store_true", help="skip writing the PGM output")
    args = ap.parse_args(argv)

    data = args.frame.read_bytes()
    try:
        decoded = decode_frame(data)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if decoded.crc_ok:
        print(f"CRC OK (computed=0x{decoded.computed_crc:08x}, stored=0x{decoded.stored_crc:08x})")
    else:
        print(f"CRC MISMATCH (computed=0x{decoded.computed_crc:08x}, stored=0x{decoded.stored_crc:08x})")

    stats = pixel_stats(decoded.out)
    print(f"pixels: {stats['count']}")
    print(f"min: {stats['min']}")
    print(f"max: {stats['max']}")
    print(f"mean: {stats['mean']:.4f}")
    print(f"non-zero: {stats['nonzero']}")

    if not args.no_pgm:
        pgm_path = args.pgm if args.pgm is not None else (Path(__file__).resolve().parent / (args.frame.stem + ".pgm"))
        write_pgm_file(pgm_path, decoded.out, width=H, height=W, maxval=4095)
        print(f"wrote PGM: {pgm_path}")

    if args.dump is not None:
        args.dump.write_bytes(u16_bytes_le(decoded.out))
        sha = hashlib.sha256(u16_bytes_le(decoded.out)).hexdigest()
        print(f"wrote raw u16 dump: {args.dump} (sha256={sha})")

    return 0 if decoded.crc_ok else 1


if __name__ == "__main__":
    sys.exit(main())
