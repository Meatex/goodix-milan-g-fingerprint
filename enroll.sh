#!/usr/bin/env bash
# Enrol a finger with live driver feedback.
#
#     sudo ./enroll.sh [finger]        # finger defaults to right-index-finger
#
# fprintd runs the driver inside its own service, so driver messages go to the
# journal rather than to fprintd-enroll's terminal, which is why a stall looks
# like total silence. This turns on debug output for the service, streams the
# interesting lines next to the enrolment prompts, and puts everything back
# afterwards.
set -uo pipefail

DROPIN=/etc/systemd/system/fprintd.service.d/99-goodixspi-debug.conf
TARGET_USER="${SUDO_USER:-$USER}"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0 [finger]" >&2
	exit 1
fi

cleanup() {
	kill "${JOURNAL_PID:-}" 2>/dev/null
	rm -f "$DROPIN"
	rmdir --ignore-fail-on-non-empty "$(dirname "$DROPIN")" 2>/dev/null
	systemctl daemon-reload
	systemctl restart fprintd 2>/dev/null
	echo
	echo "Debug logging removed; fprintd restarted normally."
}
trap cleanup EXIT

mkdir -p "$(dirname "$DROPIN")"
cat >"$DROPIN" <<'EOF'
[Service]
Environment=G_MESSAGES_DEBUG=all
EOF
systemctl daemon-reload
systemctl restart fprintd
sleep 1

# Surface only the lines that say something about what the sensor is doing.
# Killing journalctl closes the pipe, which ends the filters behind it.
journalctl -u fprintd -f -n 0 --output=cat \
	> >(grep --line-buffered -E "OTP|FDT |finger down|finger up|finger off|already on|reference|captured frame|empty|invalid|never settled|chip id" |
		sed -u 's/^/    [driver] /') 2>&1 &
JOURNAL_PID=$!

echo
echo "############################################################"
echo "#  1. KEEP THE SENSOR CLEAR until it says 'Enrolling'.     #"
echo "#     Calibration measures the empty platen first.         #"
echo "#  2. Then press firmly and lift, 32 times. Vary it:       #"
echo "#     centred, rolled to each edge, toward tip and base.   #"
echo "#     Coverage is what makes later presses match.          #"
echo "############################################################"
echo

fprintd-enroll ${1:+-f "$1"} "$TARGET_USER"
status=$?

sleep 1
echo
echo "fprintd-enroll exit status: $status"
exit $status
