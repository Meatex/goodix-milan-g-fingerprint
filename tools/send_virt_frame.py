#!/usr/bin/env python3
"""Feed a real captured frame into libfprint's virtual-image device.

This isolates one question: is the image our sensor produces good enough for
NBIS minutiae extraction? It answers that without needing finger detection,
the real device, or root, by replaying phase1/frame-raw.bin through the
virtual_image driver exactly as sendvirtimg.py would replay a PNG.

Wire format (examples/sendvirtimg.py): struct ii {width, height} then
width*height bytes, rows padded up to a multiple of 4 pixels.

Ridges are sent dark, matching FPI_IMAGE_COLORS_INVERTED in goodixspi.c.
"""
import os
import socket
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from decode_frame import decode_frame  # the independent decoder, not probe/
W, H = 176, 54


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "/home/skinny/Projects/fingerprint/phase1/frame-raw.bin"
    frame = open(path, "rb").read()

    decoded = decode_frame(frame)
    if not decoded.crc_ok:
        sys.exit(f"CRC mismatch in {path}; refusing to send a corrupt frame")
    pixels = decoded.out

    # 12-bit -> 8-bit, inverted so ridges are dark, matching
    # FPI_IMAGE_COLORS_INVERTED in goodixspi.c.
    grey = [255 - (p >> 4) for p in pixels]

    pad_w = (W + 3) // 4 * 4
    pad_h = (H + 3) // 4 * 4
    buf = bytearray([255] * (pad_w * pad_h))   # white background
    for y in range(H):
        row = grey[y * W:(y + 1) * W]
        buf[y * pad_w:y * pad_w + W] = bytes(row)

    payload = struct.pack("ii", pad_w, pad_h) + bytes(buf)

    sockaddr = os.environ["FP_VIRTUAL_IMAGE"]
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(sockaddr)
    sock.sendall(payload)
    sock.close()
    print(f"sent {pad_w}x{pad_h} image ({len(payload)} bytes) from {path}")


if __name__ == "__main__":
    main()
