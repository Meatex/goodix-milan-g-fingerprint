#!/usr/bin/env python3
"""Decide whether gpiochip0 line 88 actually belongs to the fingerprint sensor.

If the edge rate is identical with the sensor held in reset and with it
released, line 88 is unrelated to the sensor and the DSDT group->line mapping
is wrong. Counts only; per-event spam is useless at this rate.
"""
import os
import select
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpio_uapi as g

CHIP = "/dev/gpiochip0"
INT_LINE = 88
RST_LINE = 130
WINDOW = 6.0


def drain(int_fd):
    """Discard events queued while the previous phase was being set up."""
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    while poller.poll(0):
        g.read_event(int_fd)


def count_edges(int_fd, seconds, label):
    drain(int_fd)
    poller = select.poll()
    poller.register(int_fd, select.POLLIN)
    deadline = time.time() + seconds
    rising = falling = 0
    stamps = []
    while time.time() < deadline:
        remaining_ms = max(0, int((deadline - time.time()) * 1000))
        if not poller.poll(min(200, remaining_ms)):
            continue
        ev = g.read_event(int_fd)
        stamps.append(ev.timestamp_ns)
        if ev.id == g.EVENT_RISING:
            rising += 1
        else:
            falling += 1
    total = rising + falling
    rate = total / seconds
    gaps = [(b - a) / 1e6 for a, b in zip(stamps, stamps[1:])]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else float("nan")
    print(
        f"  {label:28s} total={total:5d}  rising={rising:4d}  falling={falling:4d}  "
        f"{rate:7.1f} ev/s  median gap={median_gap:7.3f} ms"
    )
    return total


def main():
    chip_fd = os.open(CHIP, os.O_RDWR)
    rst_fd = g.request_lines(chip_fd, [RST_LINE], g.FLAG_OUTPUT, "gxfp-cond-rst", output_values=0)
    int_fd = g.request_lines(
        chip_fd,
        [INT_LINE],
        g.FLAG_INPUT | g.FLAG_EDGE_RISING | g.FLAG_EDGE_FALLING,
        "gxfp-cond-int",
    )

    print(f"== edge activity on line {INT_LINE}, {WINDOW:.0f}s windows ==")

    g.set_values(rst_fd, mask=1, bits=0)
    time.sleep(0.2)
    a = count_edges(int_fd, WINDOW, "reset ASSERTED (low)")

    g.set_values(rst_fd, mask=1, bits=1)
    time.sleep(0.2)
    b = count_edges(int_fd, WINDOW, "reset RELEASED, untouched")

    print(f"\n  >>> TOUCH AND HOLD THE SENSOR FOR {WINDOW:.0f}s <<<")
    c = count_edges(int_fd, WINDOW, "reset RELEASED, touching")

    print("\n== verdict ==")
    spread = max(a, b, c) - min(a, b, c)
    baseline = max(1, min(a, b, c))
    if spread / baseline < 0.15:
        print("  edge rate is independent of reset state and touch")
        print(f"  -> line {INT_LINE} is NOT the fingerprint interrupt; mapping is wrong")
    else:
        print("  edge rate responds to reset/touch -> line is sensor-related")

    g.set_values(rst_fd, mask=1, bits=0)
    for fd in (int_fd, rst_fd, chip_fd):
        os.close(fd)


if __name__ == "__main__":
    main()
