#!/usr/bin/env bash
# Wire fingerprint auth into sudo, polkit and the Omarchy lock screen.
#
#     sudo packaging/setup-pam-fingerprint.sh     (install.sh runs this for you)
#
# This is the PAM half of `omarchy setup security fingerprint`, replicated
# faithfully (same stacks, same clamshell gate, same ordering). The wizard
# itself cannot be used on this machine for two reasons:
#
#   1. omarchy-hw-fingerprint only scans /sys/bus/usb/devices. This sensor is
#      SPI/ACPI, so detection returns "no fingerprint sensor" and the wizard
#      exits before doing anything.
#   2. The wizard then runs
#        pacman -S --needed --noconfirm --ask 4 libfprint-git fprintd usbutils
#      and omarchy-pkg-missing tests with `pacman -Q libfprint-git`, which
#      matches package NAMES and ignores `provides`. Our libfprint-goodixspi
#      would therefore be seen as missing, and --ask 4 auto-accepts replacing
#      it with libfprint-git, which has no Milan-G driver. That silently
#      uninstalls the working driver.
#
# Run this only AFTER `fprintd-enroll` and `fprintd-verify` both succeed:
# pointing PAM at pam_fprintd before a print exists locks you into a failing
# prompt. That ordering is the wizard's own, and it is deliberate.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

TARGET_USER="${SUDO_USER:-$USER}"

# Match the enumerated finger lines (" - #0: right-index-finger") rather than
# any prose. An earlier version grepped for "Fingers enrolled", a string this
# fprintd never prints, so the check failed for users who were enrolled.
if ! fprintd-list "$TARGET_USER" 2>/dev/null | grep -qE '^[[:space:]]*-[[:space:]]*#[0-9]+:'; then
	echo "No enrolled fingerprints for $TARGET_USER." >&2
	echo >&2
	echo "fprintd-list said:" >&2
	fprintd-list "$TARGET_USER" 2>&1 | sed 's/^/    /' >&2
	echo >&2
	echo "Enrol with:  sudo $(dirname "$(readlink -f "$0")")/../enroll.sh" >&2
	echo "then check:  fprintd-verify" >&2
	exit 1
fi

# Skips pam_fprintd when the lid is shut and the reader is unreachable, so PAM
# falls through to the password prompt instead of blocking on a dead sensor.
# pam_exec needs a literal absolute path, hence /usr/bin rather than $OMARCHY_PATH.
GATE="auth      [success=1 default=ignore] pam_exec.so quiet /usr/bin/omarchy-hw-laptop-closed"

backup() {
	[ -f "$1" ] && cp -a "$1" "$1.bak.$(date +%s)"
}

configure_stack() {
	local file="$1"
	backup "$file"
	if ! grep -q pam_fprintd.so "$file"; then
		echo "Configuring $(basename "$file") for fingerprint authentication..."
		sed -i '1i auth      sufficient pam_fprintd.so' "$file"
	fi
	if ! grep -q 'omarchy-hw-laptop-closed' "$file"; then
		echo "Adding clamshell gate to $(basename "$file")..."
		sed -i "/pam_fprintd\.so/i $GATE" "$file"
	fi
}

configure_stack /etc/pam.d/sudo

if [ -f /etc/pam.d/polkit-1 ]; then
	configure_stack /etc/pam.d/polkit-1
else
	echo "Creating polkit configuration with fingerprint authentication..."
	tee /etc/pam.d/polkit-1 >/dev/null <<EOF
$GATE
auth      sufficient pam_fprintd.so
auth      required pam_unix.so

account   required pam_unix.so
password  required pam_unix.so
session   required pam_unix.so
EOF
fi

echo "Configuring lock screen for fingerprint authentication..."
tee /etc/pam.d/omarchy-lock-fingerprint >/dev/null <<'EOF'
#%PAM-1.0
auth       required                    pam_fprintd.so
account    include                     system-local-login
EOF

echo
echo "Done. Fingerprint now works for sudo, polkit and the lock screen (Super + Ctrl + L)."
echo "Backups of any modified stack are alongside the originals as *.bak.<epoch>."
echo
echo "If anything misbehaves, restore with:"
echo "  sudo cp /etc/pam.d/sudo.bak.<epoch> /etc/pam.d/sudo"
