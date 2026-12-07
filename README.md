# Goodix Milan-G (GXFP3200) fingerprint driver for Linux

A working libfprint driver for the SPI fingerprint sensor in the ASUS ZenBook
Flip S (UX370UAR), reverse-engineered from the vendor's Windows driver. The
sensor is an ACPI-enumerated SPI device with no prior Linux support.

Enrolment, verification and PAM integration work. The driver is packaged so it
survives system updates.

## What this is

| | |
|---|---|
| Device | `ACPI\GXFP3200`, chip id `0x002208A4`, Goodix "Milan-G" |
| Bus | SPI via `spidev`, interrupt and reset on `gpiochip0` lines 88 and 130 |
| Frame | 176 wire lines x 54 samples, 12-bit, 17956 bytes with a CRC-32/MPEG-2 |
| Matching | Correlation against a 32-template gallery, not minutiae (see below) |
| Package | `libfprint-goodixspi`, a patched libfprint that replaces the stock one |

## Install

```bash
cd packaging && makepkg -f
sudo pacman -U libfprint-goodixspi-*.pkg.tar.zst
sudo systemctl restart fprintd
```

Upgrading from `pkgrel` 2 or earlier: the driver now captures at the
sensor's own OTP gain, so prints enrolled before are rejected (fprintd
reports a data error and PAM falls through to the password). Delete and
re-enrol: `fprintd-delete $USER`, then the steps below.

If an earlier setup left `/etc/udev/rules.d/60-goodix-spidev.rules` behind,
remove it; the packaged rule replaces it:

```bash
sudo rm /etc/udev/rules.d/60-goodix-spidev.rules
```

Then enrol and verify:

```bash
sudo ./RUN-ENROLL-DEBUG.sh     # 32 presses, with live driver feedback
fprintd-verify
sudo packaging/setup-pam-fingerprint.sh    # sudo, polkit, lock screen
```

**Do not run `omarchy setup security fingerprint`.** It cannot detect an
SPI/ACPI reader (it only scans USB), and it would install stock `libfprint-git`
over this driver. `setup-pam-fingerprint.sh` does the same PAM work.

Enrol with deliberate variation - centred, rolled to each edge, toward the tip
and base. Coverage is the entire mechanism, not a formality.

## Why correlation instead of minutiae

libfprint's usual path is NBIS: extract minutiae, match with bozorth3. That
cannot work on this sensor, and the reason is the sensor, not the driver.

A genuine reference fingerprint from a *working* sensor, cropped to this
geometry and pushed through the identical pipeline:

| source | pixels | minutiae |
|---|---|---|
| full reference print | 166k | 77 |
| 176x176 window | 31k | 20 |
| 96x96 window | 9.2k | 5 |
| **176x54 window, our geometry** | **9.5k** | **3** |

bozorth3 needs roughly 20. Minutiae track finger *area*, and one press of this
sensor covers a small patch of skin. Upscaling to manufacture minutiae was
tried and measured: it produced impostor scores *higher* than genuine ones.

The driver instead correlates the conditioned ridge field against every
enrolled template and accepts on the best match - which is also how the
vendor's own engine works.

## Measured accuracy

At the shipped threshold of **0.55**, with a 32-template gallery. Best score
from one of the enrolled user's other fingers (the hard impostor case):

```
                        gain 0x0080          OTP gain 0xE0 (driver)
phase10 / phase13       0.438                0.451
phase14, paired         0.516                0.490
another person          0.374                not measured
live genuine verifies   0.62 .. 0.81         0.42 .. 0.82 (7/10 at 0.50, 6/10 at 0.55)
```

`phase14` captured every press at both gains back to back, so placement is
identical: genuine acceptance is the same at either gain, and the OTP gain
keeps impostors lower. At the old gain one of the user's own fingers scored
0.516 and would have passed the previous 0.50 threshold. 0.55 leaves 0.06
above the worst impostor seen at the driver's gain.

Each study is 704 cross-finger comparisons. Zero false accepts bounds the
false-accept rate to roughly under 0.4% by the rule of three - a ceiling from
a sample, not a measured rate. A 0.01% claim would need tens of thousands of
comparisons across many people.

Treat it as convenience authentication with a password behind it. Both PAM
stacks use `sufficient`, so a failed or absent fingerprint always falls
through to a password prompt. Full-disk encryption is untouched: LUKS is
unlocked from the initramfs, long before PAM exists.

Two properties worth knowing:

- **Accept rate depends on gallery coverage and on the sitting.** It climbs
  with gallery size, and how far depends on how varied the enrolment presses
  were: 93% at 25 templates in one sitting, around 40-50% in two others.
- **The margin is thin.** The worst impostors sit 0.06 below the threshold,
  so there is no room to lower it to chase the last few percent of presses.

## Layout

```
libfprint/          upstream clone (gitignored); the deliverable is the patch
packaging/          PKGBUILD, goodixspi.patch, PAM setup, pacman hook
docs/               protocol notes recovered from the vendor binary
probe/              Python hardware probes used to derive the protocol
research/           one-off experiment runners from the RE phase
tools/              offline analysis: matcher evaluation and unit tests
phase*/             study reports and logs backing specific claims; the raw
                    frames are fingerprints and stay local (gitignored)
RUN-ENROLL-DEBUG.sh enrol with live driver output
RUN-VERIFY-DEBUG.sh verify repeatedly, showing the score for each press
RUN-STUDY.sh        collect enrolment/impostor sets and score separation
```

The driver itself is three files, applied to libfprint by `goodixspi.patch`:

- `drivers/goodixspi.c` - bring-up, OTP, calibration, finger detection, capture
- `drivers/goodixspi_fdt.c` - the vendor's OTP and finger-detect arithmetic
- `drivers/goodixspi_match.c` - conditioning, correlation, template storage

## Tests

```bash
tools/build-tests.sh
```

Covers the stored-print encoding (round trip, absent flat-field reference,
foreign payloads), the OTP and finger-detect arithmetic against tables that
worked on the hardware, and device construction - the latter because a
malformed driver class aborts fprintd at startup for *every* reader on the
machine.

`tools/build-ncc.sh` builds the matcher evaluation tool, which links the
driver's own matcher so the numbers above come from shipping code.

## Finger detection

Press and lift both come from the sensor's finger-detect interrupt, armed
the way the vendor driver arms it: per-part OTP calibration, a measured
clear-platen baseline, and an up table rebuilt from a finger-present
baseline before every lift. An earlier version polled frames for the lift
because the up-arm "fired 23 ms after arming regardless of finger state";
that was our sequence, not the part. See `docs/up-path-otp.md` and
`phase12/fdt-otp.txt`.

## Known limits

- **No adaptive enrolment.** The vendor accumulates up to 40 templates during
  normal use. libfprint has no mechanism for a driver to persist a template
  learned during verification, so the gallery is fixed at enrolment.
- **Impostor evidence is thin.** Two people, 704 comparisons.

## Provenance

The protocol was recovered by static analysis of `gfspi.dll` and
`EngineAdapter.dll` from the vendor's Windows driver package, and verified
against the hardware. Those binaries are kept locally as the evidence base and
are deliberately not committed: reverse engineering for interoperability is
protected, redistributing the vendor blob is not.

`docs/evidence-ledger.md` records which claims are confirmed by hardware, which
by disassembly, and which were assumed - several early conclusions were later
overturned by measurement and are marked as such.
