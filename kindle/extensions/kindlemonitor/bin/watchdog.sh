#!/bin/sh
# Restore Kindle Home if extra-display mode is abandoned.
# USB unplug used to leave lab126_gui stopped with no SSH and no KUAL.
# This process lives on the Kindle, so it still runs after the cable is pulled.

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config

echo "$$" > "${KM_WATCHDOG_PID}"
km_log "watchdog start pid=$$"

usb_carrier() {
	for n in usb0 usb1 rndis0; do
		f="/sys/class/net/${n}/carrier"
		[ -f "${f}" ] || continue
		cat "${f}" 2>/dev/null || echo 0
		return 0
	done
	echo missing
}

viewer_alive() {
	if [ -f "${KM_VIEWER_PID}" ]; then
		vpid=$(cat "${KM_VIEWER_PID}" 2>/dev/null)
		if [ -n "${vpid}" ] && kill -0 "${vpid}" 2>/dev/null; then
			return 0
		fi
	fi
	return 1
}

usb_down=0
viewer_dead=0
started=$(date +%s 2>/dev/null || echo 0)

while [ -f "${KM_RUNFLAG}" ]; do
	km_wait_ms 3000

	car=$(usb_carrier)
	# usb0 is often present with carrier=0 when USBNet is on but the
	# cable is unplugged (Wi-Fi SSH). Do not treat that as "unplug".
	# Only trip USB-down after we have actually received frames.
	if [ "${car}" = "0" ] && [ -f "${KM_FRAME_STAMP}" ]; then
		usb_down=$((usb_down + 1))
	else
		usb_down=0
	fi

	if viewer_alive; then
		viewer_dead=0
	else
		viewer_dead=$((viewer_dead + 1))
	fi

	now=$(date +%s 2>/dev/null || echo 0)
	no_frames=0
	if [ -f "${KM_FRAME_STAMP}" ]; then
		last=$(cat "${KM_FRAME_STAMP}" 2>/dev/null || echo 0)
		if [ "${now}" -gt 0 ] && [ "${last}" -gt 0 ] 2>/dev/null; then
			age=$((now - last))
			if [ "${age}" -gt 90 ]; then
				no_frames=1
			fi
		fi
	else
		if [ "${now}" -gt 0 ] && [ "${started}" -gt 0 ] 2>/dev/null; then
			waited=$((now - started))
			if [ "${waited}" -gt 90 ]; then
				no_frames=1
			fi
		fi
	fi

	# USB unplug after we were streaming, or dead viewer.
	# Do not trip on "no frames" — that killed the viewer while the Mac
	# was still connecting, leaving a blank clock.
	if [ "${usb_down}" -ge 4 ] || [ "${viewer_dead}" -ge 3 ]; then
		km_log "watchdog trip usb_down=${usb_down} viewer_dead=${viewer_dead} no_frames=${no_frames} carrier=${car}"
		break
	fi
done

rm -f "${KM_WATCHDOG_PID}"
if [ -f "${KM_STOPPING}" ]; then
	km_log "watchdog exit: stop already in progress"
	exit 0
fi
km_log "watchdog restoring Home"
exec /bin/sh "${KM_EXT_DIR}/bin/display.sh" stop
