#!/usr/bin/env bash
# Enroll with live driver feedback.
#
#     sudo ~/Projects/fingerprint/RUN-ENROLL-DEBUG.sh
#
# fprintd runs the driver inside its own service, so driver messages go to the
# journal rather than to fprintd-enroll's terminal, which is why a stall looks
# like total silence. This turns on debug output for the service, streams the
# interesting lines next to the enrollment prompts, and puts everything back
# afterwards.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase3"
DROPIN=/etc/systemd/system/fprintd.service.d/99-goodixspi-debug.conf
TARGET_USER="${SUDO_USER:-$USER}"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0" >&2
	exit 1
fi

mkdir -p "$OUT"

cleanup() {
	kill "${TAIL_PID:-}" 2>/dev/null
	rm -f "$DROPIN"
	rmdir --ignore-fail-on-non-empty "$(dirname "$DROPIN")" 2>/dev/null
	systemctl daemon-reload
	systemctl restart fprintd 2>/dev/null
	echo
	echo "Debug logging removed; fprintd restarted normally."
	echo "Full journal saved to $OUT/enroll-journal.txt"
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

: >"$OUT/enroll-journal.txt"
journalctl -u fprintd -f -n 0 --output=cat >"$OUT/enroll-journal.txt" 2>&1 &
TAIL_PID=$!

# Surface only the lines that say something about what the sensor is doing.
tail -f "$OUT/enroll-journal.txt" 2>/dev/null |
	grep --line-buffered -E "OTP|FDT |finger down|finger up|finger off|already on|reference|captured frame|empty|invalid|never settled|chip id" |
	sed -u 's/^/    [driver] /' &
TAIL_PID2=$!

echo
echo "############################################################"
echo "#  1. KEEP THE SENSOR CLEAR until it says 'Enrolling'.     #"
echo "#     Calibration measures the empty platen first.         #"
echo "#  2. Then press firmly and lift, repeatedly.              #"
echo "#     Driver feedback appears inline as [driver] lines.    #"
echo "############################################################"
echo

fprintd-enroll "$TARGET_USER"
status=$?

sleep 1
kill "$TAIL_PID2" 2>/dev/null
echo
echo "fprintd-enroll exit status: $status"
chown -R "$TARGET_USER" "$OUT" 2>/dev/null
exit $status
