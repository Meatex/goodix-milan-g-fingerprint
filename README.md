# Goodix Milan-G (GXFP3200) fingerprint reader on Arch

Setup kit for the SPI fingerprint sensor in the ASUS ZenBook Flip S
(UX370UAR). Stock libfprint has no driver for it; this repo builds a patched
libfprint (`libfprint-goodixspi`) with one, reverse-engineered from the
vendor's Windows driver, and wires it into sudo, polkit and the Omarchy lock
screen.

## Setting it up after a fresh install

```bash
git clone https://github.com/Meatex/goodix-milan-g-fingerprint.git
cd goodix-milan-g-fingerprint
./install.sh
```

Run it as your normal user; it asks for sudo when it needs it. It:

1. builds and installs `libfprint-goodixspi` (say **y** if pacman asks to
   remove stock `libfprint`),
2. installs `fprintd`,
3. binds the sensor to `spidev` (if it asks you to reboot, do so and run
   `./install.sh` again; it skips finished steps),
4. enrols your finger with `enroll.sh`: keep the sensor clear until it says
   *Enrolling*, then give 32 presses with deliberate variation (centred,
   rolled to each edge, toward the tip and base),
5. checks the finger verifies,
6. enables fingerprint for sudo, polkit and the lock screen
   (`packaging/setup-pam-fingerprint.sh`; originals are backed up as
   `*.bak.<epoch>`).

**Do not run `omarchy setup security fingerprint`.** It only looks for USB
readers, and it installs stock `libfprint-git` over this driver. The pacman
hook in the package warns if anything replaces it.

## Day to day

- **Re-enrol** (if presses are often rejected): `sudo fprintd-delete $USER`,
  then `sudo ./enroll.sh`. Rejections mean the enrolment didn't cover enough
  of the finger.
- **System updates** leave it alone: the package is not in the repos, so
  `pacman -Syu` never touches it.
- **A password always works.** PAM uses fingerprint as `sufficient`, so a
  failed or absent finger falls through to the password prompt. Disk
  encryption (LUKS) is unaffected. Treat it as a convenience: at the
  driver's 0.55 threshold the worst impostor measured scored 0.49, with zero
  false accepts in 704 comparisons.

## Troubleshooting

| Symptom | Check |
|---|---|
| `fprintd-list` finds no device | `ls /dev/spidev0.0` should exist; if not, reboot |
| CRC or short-read errors | `cat /sys/module/spidev/parameters/bufsiz` should print 65536; reboot if not |
| "unable to open gpiochip" | the package's fprintd drop-in is missing: reinstall the package |
| Anything else | `journalctl -u fprintd -b` |

## Removing it

```bash
sudo pacman -S libfprint          # replaces libfprint-goodixspi
```

Then restore the PAM stacks from the `*.bak.<epoch>` copies in `/etc/pam.d`.

## What's in here

```
install.sh                         the whole setup, start to finish
enroll.sh                          enrol with live driver feedback
packaging/PKGBUILD                 builds libfprint 1.94.100 + the driver
packaging/goodixspi.patch          the driver itself
packaging/setup-pam-fingerprint.sh sudo, polkit and lock screen PAM setup
packaging/*.conf, *.hook, *.install  spidev buffer size, fprintd GPIO access,
                                   replacement warning, fprintd restart
```

The reverse-engineering notes, probes and studies behind the driver are in
the git history up to the commit that removed them; raw captures and vendor
binaries were never published.
