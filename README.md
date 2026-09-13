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

At the shipped threshold of 0.50, with a 32-template gallery:

```
genuine presses     0.62 .. 0.81      (7 of 8 accepted in live use)
own other fingers   max 0.438
another person      max 0.374
```

704 cross-finger comparisons, zero false accepts. By the rule of three that
bounds the false-accept rate to roughly under 0.4% - a ceiling from a sample,
not a measured rate. A 0.01% claim would need tens of thousands of comparisons
across many people.

Treat it as convenience authentication with a password behind it. Both PAM
stacks use `sufficient`, so a failed or absent fingerprint always falls
through to a password prompt. Full-disk encryption is untouched: LUKS is
unlocked from the initramfs, long before PAM exists.

Two properties worth knowing:

- **Accept rate depends on gallery coverage.** 0% at one template, ~40% at
  ten, ~90% at twenty. Below about twenty the sensor is unreliable.
- **The margin is thin by design.** Impostors peak at 0.438 against a 0.50
  threshold, so there is no room to lower it to chase the last few percent of
  presses.

## Layout

```
libfprint/          upstream clone (gitignored); the deliverable is the patch
packaging/          PKGBUILD, goodixspi.patch, PAM setup, pacman hook
docs/               protocol notes recovered from the vendor binary
probe/              Python hardware probes used to derive the protocol
research/           one-off experiment runners from the RE phase
tools/              offline analysis: matcher evaluation and unit tests
phase*/             captured frames backing specific claims
RUN-ENROLL-DEBUG.sh enrol with live driver output
RUN-VERIFY-DEBUG.sh verify repeatedly, showing the score for each press
RUN-STUDY.sh        collect enrolment/impostor sets and score separation
```

The driver itself is two files, applied to libfprint by `goodixspi.patch`:

- `drivers/goodixspi.c` - bring-up, calibration, finger detection, capture
- `drivers/goodixspi_match.c` - conditioning, correlation, template storage

## Tests

```bash
tools/build-tests.sh
```

Covers the stored-print encoding (round trip, absent flat-field reference,
foreign payloads) and device construction - the latter because a malformed
driver class aborts fprintd at startup for *every* reader on the machine.

`tools/build-ncc.sh` builds the matcher evaluation tool, which links the
driver's own matcher so the numbers above come from shipping code.

## Known limits

- **FDT interrupt-driven lift detection does not work.** The vendor's
  finger-up path was reimplemented twice and never fired correctly; the driver
  detects lift from image statistics instead. See `docs/up-path-2.md`.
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
