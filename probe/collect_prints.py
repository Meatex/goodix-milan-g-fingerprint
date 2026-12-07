#!/usr/bin/env python3
"""Collect labelled frames from several fingers, for security measurement.

Why
---
Verification currently accepts the wrong finger.  Every measurement taken so
far only asked whether two frames of the SAME finger match - which cannot
detect a matcher that accepts anything with ridges on it.  What was never
measured is the impostor distribution: how a frame of one finger scores
against a frame of a different one.

Without that, no threshold can be justified and no claim about security means
anything.  This collects several frames per finger, labelled, so
tools/img_match can report both distributions and say whether they overlap.

Usage:
    collect_prints.py <label> [count]

Run it once per finger with a distinct label, e.g.

    collect_prints.py right-index 6
    collect_prints.py right-middle 6
    collect_prints.py left-index 6

then:

    tools/img_match --map highpass --out 264x264 phase6/*.bin

Frames are named <label>-<n>.bin, which is the labelling img_match expects.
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
from fdt_calib import (
    DLCFG_TYPE2, FDT_DOWN, FDT_REGS, postprocess, read_fdt_base,
)
from otp_gain import derive_gain, otp_valid, read_otp

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
OUTDIR = os.environ.get("COLLECT_OUTDIR",
                       "/home/skinny/Projects/fingerprint/phase6")

# Time allowed for the finger to come off between presses. Long enough that
# the next arm is not looking at a finger still on the platen.
LIFT_PAUSE_S = 1.5

# A press that never arrives must not wedge the run.
MAX_ATTEMPTS_PER_FRAME = 4

# The vendor's engine takes a frame STACK per sample, not one frame: its
# input struct carries frame_count at +0x18 and rejects zero outright
# ("frame_count should not be zero", EngineAdapter.dll 0x1800012e3). Capturing
# a burst lets us average, which raises SNR with real data instead of
# inventing detail by interpolation.
BURST = 4

# Events younger than this after an arm are the arm's own writes landing,
# not a finger. Measured at 23-24 ms; real presses came no sooner than 595 ms.
SETTLE_S = 0.10


def drain(poller, int_fd):
    while poller.poll(0):
        g.read_event(int_fd)


def frame_spread(frame):
    """5-95 percentile spread, the driver's presence metric."""
    px = transpose(unpack12(frame))
    s = sorted(px)
    n = len(s)
    return s[n - n // 20] - s[n // 20]


def average_frames(frames):
    """Mean of a burst, re-encoded into the wire format.

    Averaging N frames of the same stationary finger cuts uncorrelated noise
    by sqrt(N) while leaving ridge structure untouched - real information,
    unlike upsampling, which can only smooth what is already there.
    """
    if len(frames) == 1:
        return frames[0]

    stacks = [unpack12(f) for f in frames]
    n = len(stacks)
    mean = [sum(s[i] for s in stacks) // n for i in range(len(stacks[0]))]

    # Re-pack into the sensor's own 4-byte/6-byte 12-bit layout so the result
    # is indistinguishable from a captured frame to every other tool.
    out = bytearray(frames[0])
    for line in range(176):
        base = line * 102
        x = 0
        pos = 0
        while x < 54:
            idx = line * 54 + x
            if 54 - x == 2:
                a, b = mean[idx], mean[idx + 1]
                out[base + pos + 0] = ((b << 4) & 0xF0) | ((a >> 8) & 0x0F)
                out[base + pos + 1] = a & 0xFF
                out[base + pos + 3] = (b >> 4) & 0xFF
                x += 2
                pos += 4
            else:
                a, b, c, d = mean[idx], mean[idx + 1], mean[idx + 2], mean[idx + 3]
                out[base + pos + 0] = ((b << 4) & 0xF0) | ((a >> 8) & 0x0F)
                out[base + pos + 1] = a & 0xFF
                out[base + pos + 2] = c & 0xFF
                out[base + pos + 3] = (b >> 4) & 0xFF
                out[base + pos + 4] = (d >> 4) & 0xFF
                out[base + pos + 5] = ((d << 4) & 0xF0) | ((c >> 8) & 0x0F)
                x += 4
                pos += 6

    # Re-stamp the CRC, which every downstream tool checks. The trailer is
    # two big-endian 16-bit halves with the LOW half first, not a plain
    # big-endian word (see check_crc in capture_image.py).
    crc = crc32_mpeg2(bytes(out[:17952]))
    out[17952] = (crc >> 8) & 0xFF
    out[17953] = crc & 0xFF
    out[17954] = (crc >> 24) & 0xFF
    out[17955] = (crc >> 16) & 0xFF
    return bytes(out)


def arm_down(spi_fd, poller, int_fd, thresholds):
    """Every vendor arm begins with wake() and a full interrupt clear
    (Milan_SetWaitFingerDown, 0x18000c518). Skipping that is why a capture
    used to leave the sensor unable to arm: the previous cause stays latched
    and the arm is silently refused."""
    wake(spi_fd)
    gx.write16(spi_fd, 0x0124, 0x00FF)
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)


def wait_press(spi_fd, poller, int_fd, thresholds, timeout_s=30):
    """Wait for a real finger-down.

    Two things make this harder than it looks, both learned the hard way:

      * Arming writes ~25 registers and issues cmd 0xC1, and those writes
        generate their own edge ~24 ms later that reports 0x0002 - byte
        identical to a real press. Anything inside the settle window is that
        artifact.
      * FDT is ONE-SHOT. The arm is consumed by whatever fires first, so
        discarding the artifact without re-arming leaves the sensor waiting
        for nothing, and no later press can ever be seen. That is exactly why
        this script could not get past the first touch.
    """
    deadline = time.time() + timeout_s
    armed_at = time.time()
    while time.time() < deadline:
        if not poller.poll(200):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        age = time.time() - armed_at

        if age < SETTLE_S:
            # Artifact of our own arming: re-arm, or the one-shot is spent.
            arm_down(spi_fd, poller, int_fd, thresholds)
            armed_at = time.time()
            continue

        if (st & 0x07FF) == 0x0002:
            return True

        # Any other cause also consumes the arm; re-arm and keep waiting.
        arm_down(spi_fd, poller, int_fd, thresholds)
        armed_at = time.time()
    return False


def average_frames(frames):
    """Mean of a burst, re-encoded into the wire format.

    Averaging N frames of the same stationary finger cuts uncorrelated noise
    by sqrt(N) while leaving ridge structure untouched - real information,
    unlike upsampling, which can only smooth what is already there.
    """
    if len(frames) == 1:
        return frames[0]

    stacks = [unpack12(f) for f in frames]
    n = len(stacks)
    mean = [sum(s[i] for s in stacks) // n for i in range(len(stacks[0]))]

    # Re-pack into the sensor's own 4-byte/6-byte 12-bit layout so the result
    # is indistinguishable from a captured frame to every other tool.
    out = bytearray(frames[0])
    for line in range(176):
        base = line * 102
        x = 0
        pos = 0
        while x < 54:
            idx = line * 54 + x
            if 54 - x == 2:
                a, b = mean[idx], mean[idx + 1]
                out[base + pos + 0] = ((b << 4) & 0xF0) | ((a >> 8) & 0x0F)
                out[base + pos + 1] = a & 0xFF
                out[base + pos + 3] = (b >> 4) & 0xFF
                x += 2
                pos += 4
            else:
                a, b, c, d = mean[idx], mean[idx + 1], mean[idx + 2], mean[idx + 3]
                out[base + pos + 0] = ((b << 4) & 0xF0) | ((a >> 8) & 0x0F)
                out[base + pos + 1] = a & 0xFF
                out[base + pos + 2] = c & 0xFF
                out[base + pos + 3] = (b >> 4) & 0xFF
                out[base + pos + 4] = (d >> 4) & 0xFF
                out[base + pos + 5] = ((d << 4) & 0xF0) | ((c >> 8) & 0x0F)
                x += 4
                pos += 6

    # Re-stamp the CRC, which every downstream tool checks. The trailer is
    # two big-endian 16-bit halves with the LOW half first, not a plain
    # big-endian word (see check_crc in capture_image.py).
    crc = crc32_mpeg2(bytes(out[:17952]))
    out[17952] = (crc >> 8) & 0xFF
    out[17953] = crc & 0xFF
    out[17954] = (crc >> 24) & 0xFF
    out[17955] = (crc >> 16) & 0xFF
    return bytes(out)


def arm_down(spi_fd, poller, int_fd, thresholds):
    """Every vendor arm begins with wake() and a full interrupt clear
    (Milan_SetWaitFingerDown, 0x18000c518). Skipping that is why a capture
    used to leave the sensor unable to arm: the previous cause stays latched
    and the arm is silently refused."""
    wake(spi_fd)
    gx.write16(spi_fd, 0x0124, 0x00FF)
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    for reg, value in zip(FDT_REGS, thresholds):
        gx.write16(spi_fd, reg, value)
    gx.write16(spi_fd, 0x0228, 0x0000)
    drain(poller, int_fd)
    gx.write_cmd(spi_fd, 0xC1)


def wait_press(spi_fd, poller, int_fd, thresholds, timeout_s=30):
    """Wait for a real finger-down.

    Two things make this harder than it looks, both learned the hard way:

      * Arming writes ~25 registers and issues cmd 0xC1, and those writes
        generate their own edge ~24 ms later that reports 0x0002 - byte
        identical to a real press. Anything inside the settle window is that
        artifact.
      * FDT is ONE-SHOT. The arm is consumed by whatever fires first, so
        discarding the artifact without re-arming leaves the sensor waiting
        for nothing, and no later press can ever be seen. That is exactly why
        this script could not get past the first touch.
    """
    deadline = time.time() + timeout_s
    armed_at = time.time()
    while time.time() < deadline:
        if not poller.poll(200):
            continue
        g.read_event(int_fd)
        st = gx.read16(spi_fd, 0x0126)
        gx.write16(spi_fd, 0x0124, st)
        age = time.time() - armed_at

        if age < SETTLE_S:
            # Artifact of our own arming: re-arm, or the one-shot is spent.
            arm_down(spi_fd, poller, int_fd, thresholds)
            armed_at = time.time()
            continue

        if (st & 0x07FF) == 0x0002:
            return True

        # Any other cause also consumes the arm; re-arm and keep waiting.
        arm_down(spi_fd, poller, int_fd, thresholds)
        armed_at = time.time()
    return False



def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    label = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 6

    os.makedirs(OUTDIR, exist_ok=True)
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                             "gxfp-collect-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-collect-int",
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

        # Capture gain(s). The driver captures at the OTP gain
        # (Milan_ReadImage writes it to 0x005C before every frame), which is
        # the default here. COLLECT_GAINS="0x0080,otp" captures every press at
        # each listed gain back to back, into one subdirectory per gain: a
        # paired comparison where finger placement is identical and only the
        # gain differs. Frames at different gains never share a directory.
        otp = read_otp(spi_fd)
        otp_gain = derive_gain(otp)[0] if otp_valid(otp)[0] else 0
        gains = []
        for tok in os.environ.get("COLLECT_GAINS", "otp").split(","):
            tok = tok.strip().lower()
            gains.append((otp_gain or 0x0080) if tok == "otp" else int(tok, 16))
        print("  capture gain(s): " + ", ".join(f"0x{gn:04X}" for gn in gains)
              + f"  (OTP gain 0x{otp_gain:04X})", flush=True)

        sets = []
        for gn in gains:
            outdir = OUTDIR if len(gains) == 1 else os.path.join(OUTDIR, f"g{gn:04X}")
            os.makedirs(outdir, exist_ok=True)
            gain_path = os.path.join(outdir, "gain.txt")
            if os.path.exists(gain_path):
                with open(gain_path) as fh:
                    if int(fh.read(), 16) != gn:
                        raise RuntimeError(f"{outdir} holds frames at another gain; "
                                           "use a fresh directory")
            else:
                with open(gain_path, "w") as fh:
                    fh.write(f"0x{gn:04X}\n")
            sets.append((gn, outdir, {0x005C: gn}))

        print("  calibrating (KEEP SENSOR CLEAR)", flush=True)
        time.sleep(0.5)
        read_fdt_base(spi_fd)
        thresholds = postprocess(read_fdt_base(spi_fd))

        # Deliberately no clear-platen capture and no image-based lift
        # detection here. A capture leaves the sensor unable to arm
        # finger-down, which is what made this script ignore the very first
        # touch; and a learned floor can latch onto a finger-present value,
        # after which every later press is rejected as "too light" and the
        # script spins forever. Collecting labelled frames needs neither:
        # the operator is in the loop, so prompt, and wait a fixed moment for
        # the finger to come off.

        # Per-pixel flat-field reference, one per gain.
        #
        # The vendor's engine applies a two-point piecewise-linear per-pixel
        # calibration before matching (docs/engine-adapter.md: PPLIB, kr[]/b[]
        # arrays with breakpoints at raw 256/2048, built from a multi-frame
        # calibration pass). We apply none, and it shows: correlating our raw
        # frames gives 0.829 between the SAME finger and 0.828 between
        # DIFFERENT fingers - a fixed pattern common to every frame swamps the
        # fingerprint entirely. Subtracting a crude estimate of it moved those
        # to 0.284 vs 0.229, so this is the single largest known gap.
        #
        # Capture it properly: several frames of the empty platen, averaged.
        for gn, outdir, overrides in sets:
            basedir = os.path.join(outdir, "base")
            os.makedirs(basedir, exist_ok=True)
            base_path = os.path.join(basedir, "clear.bin")
            if os.path.exists(base_path):
                continue
            print(f"\n  >>> KEEP THE SENSOR COMPLETELY CLEAR (reference at 0x{gn:04X}) <<<",
                  flush=True)
            time.sleep(2.0)
            clear = []
            for _ in range(8):
                f = capture_once(spi_fd, int_fd, scramble=False, overrides=overrides)
                if f is not None and check_crc(f):
                    clear.append(f)
            if clear:
                with open(base_path, "wb") as fh:
                    fh.write(average_frames(clear))
                print(f"  flat-field reference from {len(clear)} clear frames"
                      f" (spread {frame_spread(average_frames(clear))})", flush=True)
            else:
                print("  could not capture a clear reference", flush=True)

            # A capture leaves the sensor unable to arm finger-down, so the
            # arm below must start from a full wake; arm_down does that.

        print(f"\n  Collecting {count} frames for '{label}'.", flush=True)
        print("  Press firmly, and vary the position slightly each time -\n"
              "  that is what real enrolment sees.", flush=True)
        if len(sets) > 1:
            print("  Each press is captured at every gain: HOLD STILL until told to lift.",
                  flush=True)
        print(flush=True)

        taken = 0
        attempts = 0
        while taken < count:
            if attempts >= MAX_ATTEMPTS_PER_FRAME:
                print(f"\n  Giving up on frame {taken + 1} after {attempts} "
                      f"attempts; collected {taken}.", flush=True)
                break
            attempts += 1
            arm_down(spi_fd, poller, int_fd, thresholds)
            print(f"  [{taken + 1}/{count}] press now...", end="", flush=True)
            if not wait_press(spi_fd, poller, int_fd, thresholds):
                print(" no press seen, retrying", flush=True)
                continue

            # Alternate which gain goes first, so any settling of the finger
            # during the press does not favour one of them.
            order = sets if taken % 2 == 0 else sets[::-1]
            bursts = {}
            for gn, outdir, overrides in order:
                burst = []
                for _ in range(BURST):
                    f = capture_once(spi_fd, int_fd, scramble=False, overrides=overrides)
                    if f is not None and check_crc(f):
                        burst.append(f)
                bursts[gn] = burst
            if not all(bursts.values()):
                print(" bad frame, retrying", flush=True)
                continue

            taken += 1
            attempts = 0

            for gn, outdir, _ in sets:
                burst = bursts[gn]
                # Individual frames, for measuring what one capture is worth.
                rawdir = os.path.join(outdir, "single")
                os.makedirs(rawdir, exist_ok=True)
                with open(os.path.join(rawdir, f"{label}-{taken}.bin"), "wb") as fh:
                    fh.write(burst[0])

                # And the averaged stack, in the same wire format so every
                # tool downstream reads it unchanged.
                path = os.path.join(outdir, f"{label}-{taken}.bin")
                with open(path, "wb") as fh:
                    fh.write(average_frames(burst))
            print(" captured " + ", ".join(
                f"0x{gn:04X} spread {frame_spread(bursts[gn][0])}" for gn, _, _ in sets),
                flush=True)

            print("      lift your finger", flush=True)
            time.sleep(LIFT_PAUSE_S)

        print(f"\n  Done. {taken} frames in " + ", ".join(d for _, d, _ in sets), flush=True)
    finally:
        g.set_values(rst_fd, mask=1, bits=0)
        for fd in (spi_fd, int_fd, rst_fd, chip_fd):
            os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
