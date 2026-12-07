#!/usr/bin/env bash
# Verify repeatedly with the match score shown for every press.
#
#     sudo ~/Projects/fingerprint/RUN-VERIFY-DEBUG.sh [presses]
#
# A pass/fail from fprintd-verify says nothing about margin. The driver logs
# the best correlation against the enrolled gallery for every attempt, but it
# goes to the journal inside fprintd's service, so a normal fprintd-verify run
# shows none of it. This surfaces those scores next to each result.
#
# What to do with the numbers: the accept threshold is 0.55, and the highest
# impostor score measured at the driver's capture gain was 0.490 (one of the
# user's own other fingers, phase14). A good
# press should land well clear of 0.55. If rejected genuine presses cluster
# just below it, the gallery needs more coverage rather than the threshold
# needing lowering - lowering it eats directly into the margin that keeps
# other fingers out.
set -uo pipefail

PROJ=/home/skinny/Projects/fingerprint
OUT="$PROJ/phase11"
DROPIN=/etc/systemd/system/fprintd.service.d/99-goodixspi-debug.conf
TARGET_USER="${SUDO_USER:-$USER}"
PRESSES="${1:-10}"

if [ "$(id -u)" -ne 0 ]; then
	echo "must run as root:  sudo $0 [presses]" >&2
	exit 1
fi

mkdir -p "$OUT"

cleanup() {
	kill "${TAIL_PID:-}" "${TAIL_PID2:-}" 2>/dev/null
	rm -f "$DROPIN"
	rmdir --ignore-fail-on-non-empty "$(dirname "$DROPIN")" 2>/dev/null
	systemctl daemon-reload
	systemctl restart fprintd 2>/dev/null
	echo
	echo "Debug logging removed; fprintd restarted normally."
	echo "Scores saved to $OUT/verify-journal.txt"
	echo
	echo "== score summary =="
	grep -oE "best score [0-9.]+" "$OUT/verify-journal.txt" 2>/dev/null |
		awk '{print $3}' | sort -n | awk '
			{ s[NR] = $1; total += $1 }
			END {
				if (NR == 0) { print "  no scores captured"; exit }
				printf "  %d presses, lowest %.3f, median %.3f, highest %.3f, mean %.3f\n",
				       NR, s[1], s[int((NR+1)/2)], s[NR], total/NR
				printf "  threshold is 0.550; highest impostor measured 0.490 (phase14, OTP gain)\n"
			}'
	chown -R "$TARGET_USER" "$OUT" 2>/dev/null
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

: >"$OUT/verify-journal.txt"
journalctl -u fprintd -f -n 0 --output=cat >"$OUT/verify-journal.txt" 2>&1 &
TAIL_PID=$!

tail -f "$OUT/verify-journal.txt" 2>/dev/null |
	grep --line-buffered -E "best score|finger off|already on|empty|stored print" |
	sed -u 's/^/    [driver] /' &
TAIL_PID2=$!

echo
echo "############################################################"
echo "#  $PRESSES verification attempts."
echo "#"
echo "#  Press the ENROLLED finger normally every time."
echo "#"
echo "#  Use normal, well-centred presses for this whole run. The point is"
echo "#  to measure the everyday margin, and mixing in edge presses or"
echo "#  another finger makes the summary meaningless - low scores then"
echo "#  cannot be told apart from genuine ones that struggled."
echo "#  Test those separately, once the baseline is known."
echo "############################################################"
echo

for i in $(seq 1 "$PRESSES"); do
	echo "--- attempt $i/$PRESSES  (press normally; Ctrl+C to stop early) ---"
	# Bounded: an attempt that never sees a finger must not wedge the run.
	timeout 25 fprintd-verify "$TARGET_USER" 2>&1 |
		grep -vE "^Using device|^found"
	rc=${PIPESTATUS[0]}
	if [ "$rc" -eq 124 ]; then
		echo "    (no finger within 25 s - moving on)"
	fi
	# Let the sensor cool. Verification is a burst of frame captures and
	# libfprint counts that as active time; back to back runs previously
	# reached FP_TEMPERATURE_HOT and fprintd cancelled the operation.
	sleep 2
done

exit 0
