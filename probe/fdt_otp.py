#!/usr/bin/env python3
"""Finger-down and finger-up FDT exactly as gfspi.dll runs it, OTP included.

Every earlier FDT experiment ran with OTP unread, i.e. on the vendor's
fdtth == 0 fallback branches. This unit's OTP gives fdtth = 0x39 and
gain = 0xE0, and the vendor applies fdtth in four places we never did:

  base scan   0x18000b8af  0x0082 = (fdtth << 8)     | low byte  (0x3980)
  down arm    0x18000c5a7  0x0082 = (fdtth << 8)     | low byte  (0x3980)
  up arm      0x18000c6ef  0x0082 = ((fdtth-2) << 8) | low byte  (0x3780)
  up table    0x18000aebc  offset +fdtth, coarse byte fdtth-2   (not +0x15 / 0x13)

The vendor also programs the twelve thresholds BEFORE the DlCfg table on
every arm (program_fdt_regs, then Milan_DlCfg), builds the post-capture up
table with Milan_FDTUpBaseCalib (min of a live 0xA2 read and a full base
scan, touchflags = OR of two 0x00C8 reads), and never discards early events.

Ground truth for every FDT event comes from the image, not from the user's
timing: right after an event a frame is captured and its 5-95 percentile
spread compared with the clear-platen floor (measured: clear ~585, light
touch 615-640, firm press 900-990). A 0x0200 with the finger still on the
glass is spurious, whenever it arrives.

Sequence:
  1. idle control: arm finger-down with the platen clear, OTP config and the
     old fdtth == 0 config, and count events nobody caused
  2. four press/hold/lift cycles, alternating the vendor's two up-table
     builders (Milan_GetFdtUpReg after a touch-detect, Milan_FDTUpBaseCalib
     after a capture)
"""
import os
import select
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
import gx_proto as gx
from capture_image import FRAME_LEN, IMAGE_ADDR, MODE5_TABLE, check_crc, transpose, unpack12
from fdt_calib import DLCFG_TYPE2, FDT_REGS, STATUS_NAMES
from otp_gain import derive_gain, otp_valid, read_otp

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130

IDLE_SECONDS = 8.0
HOLD_SECONDS = 6.0
LIFT_WINDOW = 8.0
PRESS_TIMEOUT = 30.0
MAX_UP_EVENTS = 8
# Same rule as the driver's lift detector (GOODIXSPI_LIFT_FLOOR_PCT).
PRESENT_PCT = 103

# Milan_DlCfg(0), 0x18003f260 - finger-down arm, 13 entries.
DLCFG_DOWN = [
    (0x00BA, 0x8001), (0x012A, 0x0082), (0x0022, 0x2001), (0x0024, 0x0014),
    (0x00CA, 0x0006), (0x0080, 0x0001), (0x005C, 0x0100), (0x0056, 0x2A02),
    (0x0058, 0x0005), (0x0082, 0x1580), (0x0066, 0x0200), (0x007C, 0x4401),
    (0x0020, 0x4010),
]
# Milan_DlCfg(1), 0x18003f298 - finger-up arm, 12 entries, no 0x00CA.
DLCFG_UP = [
    (0x00BA, 0x8001), (0x012A, 0x0200), (0x0022, 0x2001), (0x0024, 0x0014),
    (0x0080, 0x0003), (0x005C, 0x0100), (0x0056, 0x2A02), (0x0058, 0x0005),
    (0x0082, 0x1380), (0x0066, 0x0200), (0x007C, 0x4401), (0x0020, 0x4010),
]
# 0x18000b7dc inline base-scan config, split around the fdtth merge.
BASE_CFG_A = [
    (0x00BA, 0x8001), (0x012A, 0x0000), (0x0022, 0x2010), (0x0024, 0x0014),
    (0x0080, 0x0001), (0x005C, 0x0100), (0x0056, 0x2A02), (0x0058, 0x0005),
    (0x0082, 0x1580), (0x0066, 0x0200), (0x007C, 0x4400), (0x0020, 0x4010),
]
BASE_CFG_B = [
    (0x00D0, 0x0000), (0x0070, 0x0000), (0x0204, 0x0000), (0x012A, 0x0000),
    (0x0022, 0x2010),
]


def log(msg=""):
    print(msg, flush=True)


def hexwords(words):
    return " ".join(f"{w:04X}" for w in words)


class Sensor:
    def __init__(self):
        self.chip_fd = os.open(CHIP, os.O_RDWR)
        self.rst_fd = g.request_lines(self.chip_fd, [RST_LINE], g.FLAG_OUTPUT,
                                      "gxfp-otp-rst", output_values=0)
        self.int_fd = g.request_lines(self.chip_fd, [INT_LINE],
                                      g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
                                      "gxfp-otp-int")
        self.spi = os.open(SPIDEV, os.O_RDWR)
        gx.set_mode0(self.spi)
        self.poller = select.poll()
        self.poller.register(self.int_fd, select.POLLIN)
        self.fdtth = 0
        self.gain = 0
        self.floor = None

    def close(self):
        g.set_values(self.rst_fd, mask=1, bits=0)
        for fd in (self.spi, self.int_fd, self.rst_fd, self.chip_fd):
            os.close(fd)

    # -- primitives -------------------------------------------------------

    def w(self, addr, value):
        gx.write16(self.spi, addr, value)

    def r(self, addr):
        return gx.read16(self.spi, addr)

    def cmd(self, c):
        gx.write_cmd(self.spi, c)

    def drain(self):
        while self.poller.poll(0):
            g.read_event(self.int_fd)

    def table(self, entries):
        for addr, value in entries:
            self.w(addr, value)

    def program_fdt_regs(self, words):
        """0x18000c764: 0x0084..0x009A in order."""
        for reg, value in zip(FDT_REGS, words):
            self.w(reg, value)

    def merge_0082(self, coarse):
        """Read-modify-write of 0x0082's high byte, as the vendor does it."""
        v = self.r(0x0082)
        self.w(0x0082, ((coarse & 0xFF) << 8) | (v & 0x00FF))
        return v

    def read_a2(self):
        return list(struct.unpack(">12H", gx.read(self.spi, 0x00A2, 24)))

    # -- vendor functions -------------------------------------------------

    def device_enable(self):
        for value in (1, 0, 1):
            g.set_values(self.rst_fd, mask=1, bits=value)
            time.sleep(0.001)
        time.sleep(0.010)
        self.w(0x0124, 0x0500)
        self.w(0x0204, 0x0000)
        self.cmd(0xC0)
        time.sleep(0.010)
        for _ in range(6):
            raw = gx.read(self.spi, 0x0000, 4)
            chipid = (raw[2] << 24) | (raw[3] << 16) | (raw[0] << 8) | raw[1]
            if chipid:
                return chipid
        raise RuntimeError("no chip id")

    def wake(self):
        """0x18000c39c. The nav-base reprogram after DlCfg(2) is omitted: we
        have no nav base, and every caller programs 0x84..0x9A right after."""
        for _ in range(6):
            self.cmd(0xC0)
            time.sleep(0.001)
            if self.r(0x000E) == 0x0010:
                break
        if self.r(0x0126) & 0x0400:
            self.table(DLCFG_TYPE2)
        self.w(0x0124, 0x00FF)

    def read_fdt_base(self, down_th, fdtth):
        """0x18000b7dc: full base scan with the 0x0082 fdtth merge."""
        self.wake()
        self.program_fdt_regs(down_th)
        self.table(BASE_CFG_A)
        if fdtth:
            self.merge_0082(fdtth)
        self.table(BASE_CFG_B)
        self.cmd(0xC1)
        time.sleep(0.001)
        self.cmd(0xA1)
        time.sleep(0.006)
        self.cmd(0xC0)
        time.sleep(0.001)
        return self.read_a2()

    @staticmethod
    def down_transform(raw):
        """0x18000ae34. No fdtth anywhere in it."""
        out = []
        for i, w in enumerate(raw):
            even = w & 0xFFFE
            if i < 8:
                out.append((even * 128 + (w >> 1)) & 0xFFFF)
            elif i < 10:
                out.append((even * 128) & 0xFFFF)
            else:
                out.append(0)
        return out

    @staticmethod
    def up_transform(raw, fdtth, touchflags):
        """0x18000aebc, both phases."""
        off = fdtth if fdtth else 0x15
        coarse = (fdtth - 2) if fdtth else 0x13
        out = []
        for i, w in enumerate(raw):
            v = ((w >> 1) + off) & 0xFFFF
            scaled = (v << 8) & 0xFFFF
            if i < 8:
                p1 = scaled | v
            elif i < 10:
                p1 = scaled
            else:
                out.append(0)
                continue
            if (touchflags >> i) & 1:
                out.append(p1)
            else:
                out.append(((coarse & 0xFF) << 8) | (p1 >> 8))
        return out

    def calibrate(self, fdtth):
        """Milan_update_allbase: DlCfg(2), two scans, repeat until they agree
        within fdtth. The first scan uses whatever thresholds are loaded."""
        tol = fdtth if fdtth else 0x15
        down_th = [0] * 12
        for attempt in range(5):
            self.table(DLCFG_TYPE2)
            a = self.read_fdt_base(down_th, fdtth)
            b = self.read_fdt_base(down_th, fdtth)
            diff = max(abs(x - y) for x, y in zip(a[:10], b[:10]))
            if diff <= tol:
                break
        log(f"    base ({attempt + 1} round(s), max diff {diff}): {hexwords(b)}")
        down_th = self.down_transform(b)
        log(f"    down thresholds: {hexwords(down_th)}")
        return down_th

    def arm_down(self, down_th, fdtth):
        """Milan_SetWaitFingerDown 0x18000c518."""
        self.wake()
        self.program_fdt_regs(down_th)
        self.table(DLCFG_DOWN)
        rb = self.merge_0082(fdtth) if fdtth else None
        self.w(0x0228, 0x0000)
        self.drain()
        self.cmd(0xC1)
        return time.perf_counter(), rb

    def arm_up(self, up_th, fdtth):
        """Milan_SetWaitFingerUp 0x18000c614."""
        self.wake()
        self.program_fdt_regs(up_th)
        self.table(DLCFG_UP)
        rb = self.merge_0082(fdtth - 2) if fdtth else None
        self.w(0x0228, 0x0000)
        self.drain()
        self.cmd(0xC1)
        return time.perf_counter(), rb

    def get_fdt_up_reg(self):
        """Milan_GetFdtUpReg 0x18000ba4c: live 0xA2, then 0x00C8."""
        raw = self.read_a2()
        c8 = self.r(0x00C8)
        return self.up_transform(raw, self.fdtth, c8), raw, c8

    def fdt_up_base_calib(self, down_th):
        """Milan_FDTUpBaseCalib 0x18000b574."""
        a = self.read_a2()
        c8a = self.r(0x00C8)
        b = self.read_fdt_base(down_th, self.fdtth)
        c8b = self.r(0x00C8)
        m = [min(x, y) for x, y in zip(a, b)]
        flags = c8a | c8b
        return self.up_transform(m, self.fdtth, flags), m, flags

    def wait_event(self, timeout):
        """One ISR pass: read 0x0126, ack it. Returns masked status or None."""
        if not self.poller.poll(int(timeout * 1000)):
            return None
        self.drain()
        st = self.r(0x0126)
        self.w(0x0124, st)
        return st & 0x07FF

    def capture(self, gain):
        """Milan_ReadImage 0x18000bba0, scrambler off. Returns pixels or None."""
        self.wake()
        for addr, value in MODE5_TABLE:
            self.w(addr, 0x0000 if addr == 0x0070 else value)
        self.w(0x0066, 0x0200)
        if gain:
            self.w(0x005C, gain)
        self.drain()
        self.cmd(0xC2)
        time.sleep(0.001)
        self.w(0x0054, 0x0110)
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline:
            st = self.wait_event(max(0.0, deadline - time.perf_counter()))
            if st == 0x0008:
                frame = gx.read(self.spi, IMAGE_ADDR, FRAME_LEN)
                if not check_crc(frame)[0]:
                    return None
                return transpose(unpack12(frame))
        return None

    def spread(self, gain=0):
        """Ground truth. gain 0 keeps the table's 0x0080, which is what the
        585/980 measurements were taken at."""
        px = self.capture(gain)
        if px is None:
            return None
        s = sorted(px)
        n = len(s)
        return s[int(n * 0.95)] - s[int(n * 0.05)]

    def present(self, spread):
        return spread is not None and spread * 100 > self.floor * PRESENT_PCT


def name(st):
    return STATUS_NAMES.get(st, "unknown")


def idle_test(sx, label, down_th, fdtth):
    """Arm finger-down on a clear platen and count what fires anyway."""
    log(f"\n  [{label}] armed for finger-down, platen clear, {IDLE_SECONDS:.0f} s")
    events = []
    armed_at, rb = sx.arm_down(down_th, fdtth)
    if rb is not None:
        log(f"    0x0082 read back 0x{rb:04X} before merge")
    end = time.perf_counter() + IDLE_SECONDS
    while time.perf_counter() < end:
        st = sx.wait_event(end - time.perf_counter())
        if st is None:
            break
        age = (time.perf_counter() - armed_at) * 1000
        sp = sx.spread()
        events.append((age, st))
        log(f"    +{age:8.1f} ms  0x{st:04X} {name(st):18s} frame spread {sp} "
            f"({'FINGER' if sx.present(sp) else 'clear'})")
        armed_at, _ = sx.arm_down(down_th, fdtth)
    log(f"    -> {len(events)} event(s) with nobody touching the sensor")
    return events


def wait_clear(sx):
    for _ in range(50):
        sp = sx.spread()
        if sp is not None and not sx.present(sp):
            return True
        time.sleep(0.2)
    return False


def press_cycle(sx, n, path, down_th):
    log(f"\n== cycle {n}: up table via "
        f"{'Milan_GetFdtUpReg (touch-detect)' if path == 'T' else 'capture + Milan_FDTUpBaseCalib'} ==")
    if not wait_clear(sx):
        log("  platen never cleared; skipping")
        return None
    res = {"path": path, "down_ms": None, "spurious": 0, "lift": None, "missed": False}

    armed_at, _ = sx.arm_down(down_th, sx.fdtth)
    log("  >>> PRESS AND HOLD THE SENSOR, DO NOT LIFT UNTIL TOLD <<<")
    end = armed_at + PRESS_TIMEOUT
    while True:
        st = sx.wait_event(max(0.0, end - time.perf_counter()))
        if st is None:
            log("  no finger-down within the timeout")
            return res
        age = (time.perf_counter() - armed_at) * 1000
        if st == 0x0002:
            res["down_ms"] = age
            log(f"  finger-down 0x0002 after {age:.0f} ms")
            break
        log(f"  +{age:.1f} ms 0x{st:04X} {name(st)} while waiting for down; re-arming")
        armed_at, _ = sx.arm_down(down_th, sx.fdtth)

    if path == "T":
        up_th, raw, flags = sx.get_fdt_up_reg()
        log(f"  live 0xA2: {hexwords(raw)}   0x00C8 = 0x{flags:04X}")
    else:
        sp = sx.spread(sx.gain)
        log(f"  capture at OTP gain 0x{sx.gain:04X}: spread {sp}")
        up_th, raw, flags = sx.fdt_up_base_calib(down_th)
        log(f"  min(live, scan): {hexwords(raw)}   0x00C8 OR = 0x{flags:04X}")
    log(f"  up thresholds: {hexwords(up_th)}")

    armed_at, rb = sx.arm_up(up_th, sx.fdtth)
    if rb is not None:
        log(f"  0x0082 read back 0x{rb:04X} before merge")
    log(f"  armed for lift. KEEP HOLDING ({HOLD_SECONDS:.0f} s)")
    lift_at = armed_at + HOLD_SECONDS
    end = lift_at + LIFT_WINDOW
    prompted = False
    events = 0
    while time.perf_counter() < end and events < MAX_UP_EVENTS:
        timeout = (lift_at if not prompted else end) - time.perf_counter()
        st = sx.wait_event(max(0.0, timeout))
        if st is None:
            if not prompted:
                log("  >>> LIFT YOUR FINGER NOW <<<")
                prompted = True
                continue
            break
        events += 1
        now = time.perf_counter()
        age = (now - armed_at) * 1000
        time.sleep(0.03)
        sp = sx.spread()
        here = sx.present(sp)
        verdict = "SPURIOUS (finger still on)" if here else "real lift"
        if st != 0x0200:
            verdict = "other"
        log(f"    +{age:8.1f} ms  0x{st:04X} {name(st):18s} spread {sp} -> {verdict}"
            f"{'  [after lift prompt]' if prompted else ''}")
        if st == 0x0200 and not here:
            res["lift"] = (now - lift_at) * 1000 if prompted else None
            if not prompted:
                log("    (finger left before the prompt - counts as a real lift)")
            return res
        if st == 0x0200:
            res["spurious"] += 1
        armed_at, _ = sx.arm_up(up_th, sx.fdtth)

    sp = sx.spread()
    res["missed"] = True
    log(f"  no valid lift event; frame now spread {sp} "
        f"({'finger still on' if sx.present(sp) else 'finger gone - lift MISSED'})")
    return res


def main():
    sx = Sensor()
    try:
        log("== bring-up ==")
        chipid = sx.device_enable()
        log(f"  chip id 0x{chipid:08X}")
        sx.wake()

        otp = read_otp(sx.spi)
        ok, why = otp_valid(otp)
        log("  OTP " + " ".join(f"{b:02X}" for b in otp))
        log(f"  OTP valid: {ok} ({why})")
        if ok:
            gain, fdtth, t = derive_gain(otp)
            if t == 0 or (t + otp[0x17]) & 0xFF != 0xFF:
                gain = fdtth = 0
            sx.gain, sx.fdtth = gain, fdtth
        log(f"  gain 0x{sx.gain:04X}  fdtth 0x{sx.fdtth:02X}")
        if not sx.fdtth:
            log("  fdtth is 0: the vendor's OTP branches would not run. Stopping.")
            return

        log("\n== clear-platen reference (KEEP THE SENSOR CLEAR) ==")
        time.sleep(1.0)
        floors = [s for s in (sx.spread() for _ in range(3)) if s is not None]
        sx.floor = min(floors)
        log(f"  frame spread floor {sx.floor} (finger counts above "
            f"{sx.floor * PRESENT_PCT // 100})")

        log("\n== calibration ==")
        log("  old config (fdtth treated as 0, what the driver does today):")
        old_th = sx.calibrate(0)
        log(f"  vendor config (fdtth 0x{sx.fdtth:02X}):")
        down_th = sx.calibrate(sx.fdtth)

        log("\n== idle control: nobody touches the sensor ==")
        idle_old = idle_test(sx, "old config", old_th, 0)
        idle_new = idle_test(sx, "vendor OTP config", down_th, sx.fdtth)

        results = []
        for n, path in enumerate(("T", "C", "T", "C"), start=1):
            r = press_cycle(sx, n, path, down_th)
            if r is not None:
                results.append(r)

        log("\n== summary ==")
        log(f"  idle down-arm events: old config {len(idle_old)}, vendor config {len(idle_new)}")
        for i, r in enumerate(results, start=1):
            down = f"{r['down_ms']:.0f} ms" if r["down_ms"] is not None else "none"
            lift = (f"{r['lift']:.0f} ms after prompt" if r["lift"] is not None
                    else ("MISSED" if r["missed"] else "early (before prompt)"))
            log(f"  cycle {i} [{r['path']}]: down {down}, spurious up {r['spurious']}, lift {lift}")
        good = [r for r in results if r["down_ms"] is not None]
        clean = [r for r in good if r["spurious"] == 0 and not r["missed"]]
        log("")
        if good and len(clean) == len(good) and not idle_new:
            log("  VERDICT: vendor OTP config gives clean FDT down AND up. Port it to the driver.")
        elif good and all(r["spurious"] == 0 for r in good):
            log("  VERDICT: no spurious lifts, but see missed lifts / idle events above.")
        else:
            log("  VERDICT: up-arm still misfires with the vendor's own configuration.")
    finally:
        sx.close()


if __name__ == "__main__":
    main()
