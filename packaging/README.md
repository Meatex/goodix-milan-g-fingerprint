# libfprint-goodixspi: Goodix Milan-G Fingerprint Sensor Support

This package provides libfprint with built-in support for the Goodix Milan-G (GXFP3200) fingerprint sensor via the SPI interface, commonly found in ASUS ZenBook Flip S UX370UAR and similar devices.

## Prerequisites

Before building, ensure you have:
- The libfprint source tarball (see "Required Inputs" below)
- The goodixspi.patch file from the libfprint working tree
- Standard build tools: meson, ninja, gcc
- Development headers for dependencies

## Required Inputs

The PKGBUILD references files that must be prepared before building:

1. **libfprint-1.94.100.tar.gz**: The upstream libfprint release tarball
   - Official source: https://gitlab.freedesktop.org/libfprint/libfprint/-/releases
   - **Action required**: Download the tarball and place it in the packaging directory
   - SHA256 checksum: To be computed after obtaining the tarball

2. **goodixspi.patch**: The unified patch file containing the Goodix Milan-G driver
   - **Action required**: Generate this from the libfprint working tree in /home/skinny/Projects/fingerprint/libfprint/ after the driver is finalized
   - Example command: `git diff HEAD~1 > goodixspi.patch` (adjust based on actual commit range)
   - This will be applied during the package build

## Building the Package

1. Navigate to this directory:
   ```bash
   cd /home/skinny/Projects/fingerprint/packaging
   ```

2. Place the required files (libfprint tarball and patch) in this directory

3. Build the package:
   ```bash
   makepkg -s
   ```
   The `-s` flag automatically installs build dependencies.

4. The resulting package will be named `libfprint-goodixspi-1.94.100-1-x86_64.pkg.tar.zst`

## Installing the Package

Install the built package (this will replace the stock libfprint):
```bash
sudo pacman -U libfprint-goodixspi-1.94.100-1-x86_64.pkg.tar.zst
```

When prompted, confirm the replacement of `libfprint` with `libfprint-goodixspi`.

## Verifying Sensor Detection

After installation, verify that the sensor is properly detected:

1. Check that the sensor is bound to spidev:
   ```bash
   ls -la /dev/spidev0.0
   ```
   Should show the device with `input` group ownership and `rw` permissions for group.

2. Check udev rules are loaded:
   ```bash
   sudo udevadm control --reload
   sudo udevadm trigger
   ```

3. Verify fprintd recognizes the sensor:
   ```bash
   fprintd-list
   ```
   Should list available fingerprint devices including the Goodix sensor.

4. Enroll a fingerprint:
   ```bash
   fprintd-enroll
   ```
   Follow the prompts to enroll a finger. The sensor will capture frames until sufficient quality is reached.

5. Verify authentication works:
   ```bash
   fprintd-verify
   ```
   Place the enrolled finger on the sensor to verify the authentication system is working.

## Troubleshooting

- **Device not found**: Ensure the ACPI device `GXFP3200` is present (`grep GXFP3200 /proc/acpi/wakeup`)
- **Permission denied**: Check that your user is in the `input` group (`groups $USER`) or run fprintd commands with sudo
- **Buffer size errors**: Verify the spidev modprobe configuration is loaded (`cat /sys/module/spidev/parameters/bufsiz` should be 65536)

## Uninstalling and Returning to Stock libfprint

To remove the Goodix-specific package and restore the standard libfprint:

1. Remove the libfprint-goodixspi package:
   ```bash
   sudo pacman -R libfprint-goodixspi
   ```

2. Reinstall the stock libfprint package:
   ```bash
   sudo pacman -S libfprint
   ```

The stock libfprint will continue to support all other fingerprint sensors but will not support the Goodix Milan-G sensor.

## File Manifest

- **PKGBUILD**: Package build configuration for Arch Linux
- **60-goodix-spidev.rules**: udev rules for sensor device binding and permissions
- **goodix-spidev.hook**: Pacman hook to notify of upstream libfprint updates
- **spidev-bufsiz.conf**: modprobe configuration to increase spidev buffer size
- **README.md**: This file

## Technical Details

### SPI Configuration
- Device: ACPI GXFP3200 on SPI0 CS0
- Speed: 4.8 MHz
- Mode: 0 (CPOL=0, CPHA=0)
- Buffer size: 65536 bytes (set via modprobe.d configuration)

### Sensor Geometry
- Resolution: 176 × 54 pixels
- Frame size: 17956 bytes (17952 payload + 4-byte CRC-32/MPEG-2)
- GPIO: Reset on gpiochip0 line 130, Interrupt on gpiochip0 line 88

### Notes on Implementation
- The on-chip scrambler is disabled (register 0x0070 = 0x0000) to eliminate LFSR complexity
- Frame data uses 12-bit pixel values with custom unpacking from 6-byte groups
- CRC validation is performed on all frame reads
