#!/usr/bin/env python3
"""
check_decoder.py -- compare a decoder's raw pixel-array output against the
authoritative fingerprint in tools/expected-frame.json.

Input: a raw dump of the decoded 12-bit-in-u16 pixel array, exactly as
tools/decode_frame.py --dump writes it: 9504 samples, uint16 little-endian,
in out[x*176+y] order (54 rows of 176 columns, row-major). See
tools/expected-frame.json's "decoded_pixel_byte_order" field and
tools/README.md for the exact contract.

This is intended to be pointed at the C driver's decoder output once it can
be built (the C driver lives under libfprint/libfprint/drivers/goodixspi*
and is out of scope for this tool -- this script only ever reads a file
path given to it on the command line).

Exit codes: 0 on match, 1 on any mismatch (with a diff summary printed to
stderr), 2 on a malformed/unreadable input file.
"""

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

EXPECTED_PIXEL_COUNT = 9504


def load_expected(path: Path) -> dict:
    with open(path, "r") as f:
        return json.load(f)


def load_dump(path: Path, pixel_count: int):
    raw = path.read_bytes()
    expected_bytes = pixel_count * 2
    if len(raw) != expected_bytes:
        raise ValueError(
            f"dump size mismatch: got {len(raw)} bytes, expected {expected_bytes} "
            f"({pixel_count} uint16 little-endian samples)"
        )
    values = struct.unpack(f"<{pixel_count}H", raw)
    return raw, values


def summarize(values):
    n = len(values)
    mn = min(values)
    mx = max(values)
    mean = sum(values) / n
    nonzero = sum(1 for v in values if v != 0)
    return {"count": n, "min": mn, "max": mx, "mean": mean, "nonzero": nonzero}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Check a decoded pixel-array dump against tools/expected-frame.json")
    ap.add_argument("dump", type=Path,
                     help="path to a raw decoder output: uint16 little-endian pixel array")
    ap.add_argument("--expected", type=Path, default=None,
                     help="path to expected-frame.json (default: tools/expected-frame.json "
                          "next to this script)")
    args = ap.parse_args(argv)

    expected_path = args.expected if args.expected is not None else (
        Path(__file__).resolve().parent / "expected-frame.json")

    try:
        expected = load_expected(expected_path)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: could not load expected fingerprint {expected_path}: {e}", file=sys.stderr)
        return 2

    pixel_count = expected["pixel_count"]

    try:
        raw, values = load_dump(args.dump, pixel_count)
    except (OSError, ValueError) as e:
        print(f"ERROR: could not load decoder dump {args.dump}: {e}", file=sys.stderr)
        return 2

    actual_sha256 = hashlib.sha256(raw).hexdigest()
    actual = summarize(values)

    mismatches = []

    if actual_sha256 != expected["decoded_pixel_sha256"]:
        mismatches.append(
            f"  sha256:  expected {expected['decoded_pixel_sha256']}\n"
            f"           actual   {actual_sha256}"
        )
    if actual["count"] != expected["pixel_count"]:
        mismatches.append(f"  count:   expected {expected['pixel_count']}, actual {actual['count']}")
    if actual["min"] != expected["pixel_min"]:
        mismatches.append(f"  min:     expected {expected['pixel_min']}, actual {actual['min']}")
    if actual["max"] != expected["pixel_max"]:
        mismatches.append(f"  max:     expected {expected['pixel_max']}, actual {actual['max']}")
    if abs(actual["mean"] - expected["pixel_mean"]) > 1e-3:
        mismatches.append(f"  mean:    expected {expected['pixel_mean']:.4f}, actual {actual['mean']:.4f}")
    if actual["nonzero"] != expected["pixel_nonzero_count"]:
        mismatches.append(
            f"  nonzero: expected {expected['pixel_nonzero_count']}, actual {actual['nonzero']}")

    if mismatches:
        print(f"FAIL: {args.dump} does not match {expected_path}", file=sys.stderr)
        print("\n".join(mismatches), file=sys.stderr)
        return 1

    print(f"PASS: {args.dump} matches {expected_path}")
    print(f"  sha256={actual_sha256}")
    print(f"  count={actual['count']} min={actual['min']} max={actual['max']} "
          f"mean={actual['mean']:.4f} nonzero={actual['nonzero']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
