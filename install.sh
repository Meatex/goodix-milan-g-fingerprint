#!/usr/bin/env bash
# Set up the Goodix Milan-G (GXFP3200) fingerprint reader on a fresh Arch or
# Omarchy install. Run as your normal user from anywhere:
#
#     ./install.sh
#
# Builds and installs libfprint-goodixspi, installs fprintd, binds the sensor,
# enrols a finger, checks that it verifies, then enables fingerprint for sudo,
# polkit and the lock screen. Safe to re-run: finished steps are skipped.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
enrolled() { fprintd-list "$USER" 2>/dev/null | grep -qE '^[[:space:]]*-[[:space:]]*#[0-9]+:'; }
# Shows fprintd-verify's output and succeeds on a match. grep reads to EOF (no
# -q) so tee never takes a SIGPIPE that pipefail would report as a failure.
verified() { { fprintd-verify "$USER" 2>&1 || true; } | tee /dev/stderr | grep 'verify-match' >/dev/null; }

[ "$(id -u)" -ne 0 ] || die "run as your normal user, not root: makepkg refuses to build as root."
grep -qsx GXFP3200 /sys/bus/acpi/devices/*/hid ||
	die "no GXFP3200 sensor in ACPI; this driver only supports the Goodix Milan-G reader."

want=$(cd packaging && source ./PKGBUILD && echo "$pkgver-$pkgrel")
have=$(pacman -Q libfprint-goodixspi 2>/dev/null | cut -d' ' -f2 || true)

if [ "$have" = "$want" ]; then
	step "libfprint-goodixspi $want already installed"
else
	step "Installing build tools"
	sudo pacman -S --needed base-devel

	step "Building libfprint-goodixspi $want (a couple of minutes)"
	(cd packaging && makepkg -sfc)

	step "Installing libfprint-goodixspi (answer y if asked to remove stock libfprint)"
	pkg=$(cd packaging && makepkg --packagelist | grep -v -- '-debug-')
	sudo pacman -U "$pkg"
fi

# After our package, so fprintd's libfprint dependency is already satisfied
# and pacman does not pull in the stock one.
step "Installing fprintd"
sudo pacman -S --needed fprintd

step "Binding the sensor"
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=spi --action=add
sudo udevadm settle
if [ ! -e /dev/spidev0.0 ] || [ "$(cat /sys/module/spidev/parameters/bufsiz 2>/dev/null)" != 65536 ]; then
	echo "The sensor is not ready yet (spidev was loaded before its config was installed)."
	echo "Reboot, then run ./install.sh again to continue from here."
	exit 1
fi
echo "/dev/spidev0.0 ready."

step "Enrolling a finger"
if enrolled && { read -rp "A finger is already enrolled. Enrol again from scratch? [y/N] " a; [[ $a != [yY]* ]]; }; then
	echo "Keeping the existing enrolment."
else
	enrolled && sudo fprintd-delete "$USER"
	sudo ./enroll.sh || die "enrolment failed; run ./install.sh again to retry."
fi

step "Checking the finger verifies"
until verified; do
	read -rp "No match. Try again? [Y/n] " a
	[[ $a == [nN]* ]] && die "verification failed; re-enrol with more varied presses: sudo ./enroll.sh"
done

step "Enabling fingerprint for sudo, polkit and the lock screen"
sudo packaging/setup-pam-fingerprint.sh

cat <<'EOF'

All set. Do NOT run `omarchy setup security fingerprint`: it cannot see this
SPI reader and would replace the driver with stock libfprint-git.
EOF
