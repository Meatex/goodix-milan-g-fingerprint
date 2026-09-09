#!/usr/bin/env python3
"""Find out what the sensor actually does when a finger lands, after FDT arming.

The C driver hangs in GX_CAP_FDT_WAIT_DOWN: it writes the FDT-down table,
issues cmd 0xC1 and then waits for a GPIO edge that never comes. Two possible
causes, and this tells them apart:

  A. the hardware never signals, because we skipped the OTP/calibration-derived
     FDT thresholds at 0x0084..0x009A and the static values never trip
  B. the driver's interrupt wait is broken

This runs the identical arming sequence from Python and then watches BOTH the
GPIO line and the status registers by polling, so it sees the event even if the
edge never fires. It also polls 0x00C8, the "Touch flag" register the vendor's
worker thread reads, which would give us a polling-based finger detect that
needs no calibration at all.

Touch and release the sensor several times during the watch window.
"""
import os
import select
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

# Registers worth watching for a finger-dependent change.
WATCH_REGS = [0x0126, 0x00C8, 0x0124, 0x0082, 0x000E]


def reset_pulse(rst_fd):
    for value in (1, 0, 1):
        g.set_values(rst_fd, mask=1, bits=value)
        time.sleep(0.001)
    time.sleep(0.010)


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-fdt-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd, [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING, "gxfp-fdt-int",
    )
    spi_fd = os.open(SPIDEV, os.O_RDWR)
    gx.set_mode0(spi_fd)

    print("== device_enable ==")
    reset_pulse(rst_fd)
    gx.write16(spi_fd, 0x0124, 0x0500)
    gx.write16(spi_fd, 0x0204, 0x0000)
    gx.write_cmd(spi_fd, 0xC0)
    time.sleep(0.010)
    raw = gx.read(spi_fd, 0x0000, 4)
    chipid = (raw[2] << 24) | (raw[3] << 16) | (raw[0] << 8) | raw[1]
    print(f"  chipid 0x{chipid:08X}")

    print("== wake ==")
    for _ in range(6):
        gx.write_cmd(spi_fd, 0xC0)
        time.sleep(0.001)
        if gx.read16(spi_fd, 0x000E) == 0x0010:
            break
    st = gx.read16(spi_fd, 0x0126)
    print(f"  0x0126 = 0x{st:04X}")
    if st & 0x0400:
        for addr, value in DLCFG_TYPE2:
            gx.write16(spi_fd, addr, value)
        print("  wrote DlCfg type-2")
    gx.write16(spi_fd, 0x0124, 0x00FF)

    print("== arm FDT finger-down ==")
    for addr, value in FDT_DOWN:
        gx.write16(spi_fd, addr, value)
    gx.write16(spi_fd, 0x0228, 0x0000)

    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    while poller.poll(0):
        g.read_event(int_fd)

    gx.write_cmd(spi_fd, 0xC1)
    print("  cmd 0xC1 issued (FDT armed)", flush=True)

    baseline = {a: gx.read16(spi_fd, a) for a in WATCH_REGS}
    print("  baseline: " + "  ".join(f"0x{a:04X}=0x{v:04X}" for a, v in baseline.items()),
          flush=True)

    print(f"\n>>> TOUCH AND RELEASE THE SENSOR REPEATEDLY FOR {WATCH:.0f} SECONDS <<<\n", flush=True)
    t0 = time.perf_counter()
    edges = 0
    seen = {}
    last_c8 = baseline[0x00C8]
    while time.perf_counter() - t0 < WATCH:
        if not poller.poll(50):
            continue
        g.read_event(int_fd)
        edges += 1
        st = gx.read16(spi_fd, 0x0126)
        masked = st & 0x07FF
        # Acknowledge, exactly as the vendor ISR does at 18000a540. Without
        # this the same cause re-asserts forever and no new event can appear.
        gx.write16(spi_fd, 0x0124, st)

        if masked not in seen:
            seen[masked] = 0
            label = {
                0x0002: "FDT FINGER DOWN",
                0x0008: "image frame ready",
                0x0010: "ESD event",
                0x0080: "state 0x0F",
                0x0200: "FDT FINGER UP",
                0x0400: "needs recalibration",
            }.get(masked, "unknown")
            print(f"  [{time.perf_counter()-t0:6.2f}s] NEW STATUS 0x{masked:04X}  {label}", flush=True)
        seen[masked] += 1

        c8 = gx.read16(spi_fd, 0x00C8)
        if c8 != last_c8:
            print(f"  [{time.perf_counter()-t0:6.2f}s] touch flag 0x00C8: "
                  f"0x{last_c8:04X} -> 0x{c8:04X}", flush=True)
            last_c8 = c8

    print(f"\n== {edges} edges in {WATCH:.0f}s; status histogram ==")
    for masked, count in sorted(seen.items(), key=lambda kv: -kv[1]):
        print(f"    0x{masked:04X}  x{count}")

    print("\n== verdict ==")
    if not seen:
        print("  No interrupts at all after arming. Either the ack silenced the line")
        print("  permanently, or FDT never asserts. Inconclusive - rerun and be sure")
        print("  you are touching the sensor during the window.")
    elif 0x0002 in seen:
        print("  FDT FIRES: 0x0002 seen -> hardware detects the finger, C driver's")
        print("  wait is the bug (it never woke on an edge).")
    elif set(seen) <= {0x0080}:
        print("  Only 0x0080 (state 0x0F) ever fires, even acknowledged.")
        print("  FDT is not arming properly -> the thresholds at 0x0084..0x009A")
        print("  need real calibration (Milan_update_allbase).")
    else:
        print("  Statuses seen but no 0x0002; see histogram above.")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (spi_fd, int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
