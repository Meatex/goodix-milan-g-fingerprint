#!/usr/bin/env python3
"""Release the GXFP3200 from reset, retry SPI, then watch its interrupt line.

Pin mapping decoded from DSDT \\_SB.PCI0.SPI0.SPBA._CRS:
  GNUM(x) = (x & 0xFFFF) + ((x >> 16 & 0xFF) * 24)
  INT token 0x02030010 -> group 3 pin 16 -> line 88  (GPP_D16), GpioInt Edge ActiveHigh
  RST token 0x0205000A -> group 5 pin 10 -> line 130 (GPP_F10), GpioIo OutputOnly
"""
import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g
from spi_liveness import classify, transfer

CHIP = "/dev/gpiochip0"
SPIDEV = "/dev/spidev0.0"
INT_LINE = 88
RST_LINE = 130
SPEED_HZ = 4_800_000
WATCH_SECONDS = 20


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)

    print("== line info before we touch anything ==")
    for off in (INT_LINE, RST_LINE):
        info = g.line_info(chip_fd, off)
        print(
            f"  line {off:3d}: name={info.name.decode() or '-':12s} "
            f"consumer={info.consumer.decode() or '-':12s} flags={g.decode_flags(info.flags)}"
        )

    print("\n== requesting reset line as output ==")
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-probe-rst", output_values=0)
    print(f"  line {RST_LINE} held low (asserted reset)")
    time.sleep(0.05)

    spi_fd = os.open(SPIDEV, os.O_RDWR)

    def sample(tag):
        rx = transfer(spi_fd, b"\x00" * 32, SPEED_HZ)
        print(f"  [{tag}] rx: {rx.hex()}")
        print(f"        -> {classify(rx)}")
        return rx

    print("\n== SPI while held in reset ==")
    sample("reset low")

    print("\n== releasing reset (line high) ==")
    g.set_values(rst_fd, mask=1, bits=1)
    for delay in (0.01, 0.05, 0.2, 0.5):
        time.sleep(delay)
        sample(f"reset high +{int(delay * 1000)}ms")

    print("\n== requesting interrupt line with both edges ==")
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-probe-int",
    )
    level = g.get_values(int_fd, mask=1)
    print(f"  line {INT_LINE} current level: {level}")

    print(f"\n>>> TOUCH THE FINGERPRINT SENSOR REPEATEDLY FOR THE NEXT {WATCH_SECONDS} SECONDS <<<\n")
    deadline = time.time() + WATCH_SECONDS
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    count = 0
    while time.time() < deadline:
        remaining_ms = max(0, int((deadline - time.time()) * 1000))
        if not poller.poll(min(1000, remaining_ms)):
            continue
        ev = g.read_event(int_fd)
        count += 1
        kind = "RISING" if ev.id == g.EVENT_RISING else "FALLING"
        print(f"  IRQ #{count:<3d} {kind:8s} t={ev.timestamp_ns / 1e9:.6f}s line={ev.offset}")
        if count <= 4:
            sample("post-irq")

    print(f"\n== {count} interrupt events observed ==")
    if count == 0:
        print("   no edges: wrong pin, sensor unpowered, or it needs an SPI init sequence first")

    os.close(int_fd)
    os.close(spi_fd)
    print("\n== restoring reset line low and releasing ==")
    g.set_values(rst_fd, mask=1, bits=0)
    os.close(rst_fd)
    os.close(chip_fd)


if __name__ == "__main__":
    main()
