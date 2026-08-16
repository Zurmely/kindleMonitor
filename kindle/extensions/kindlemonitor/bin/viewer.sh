#!/bin/sh
# Frame / control viewer. Started by display.sh (daemonized).
# Accepts TCP messages on PORT, and file drops in KM_INBOX.
#
# TCP (one connection per message):
#   KM FRAME <nbytes>\n<png bytes>
#   KM BRIGHT <0-24>\n
#   KM QUIT\n
#   KM PING\n

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config

# If launched via KUAL/display.sh, FBINK may already be staged.
if [ -x "${KM_STAGE_DIR}/bin/fbink" ]; then
	FBINK="${KM_STAGE_DIR}/bin/fbink"
fi

mkdir -p "${KM_INBOX}" "${KM_STAGE_DIR}" 2>/dev/null || true
echo "$$" > "${KM_VIEWER_PID}"
touch "${KM_RUNFLAG}"

FRAME_N=0
MSGFILE="${KM_STAGE_DIR}/msg.bin"
PNGFILE="${KM_STAGE_DIR}/frame.png"

# Ignore GUI teardown. USR1 or missing runflag means stop.
trap '' TERM
trap 'rm -f "${KM_RUNFLAG}"; exit 0' USR1 INT HUP

km_log "viewer start pid=$$ port=${PORT}"

find_nc() {
	for c in nc busybox; do
		command -v "${c}" >/dev/null 2>&1 || continue
		echo "${c}"
		return 0
	done
	# usbnetlite / USBNetwork busybox
	for c in /mnt/us/usbnet/bin/busybox /usr/local/bin/nc /usr/bin/nc; do
		[ -x "${c}" ] || continue
		echo "${c}"
		return 0
	done
	return 1
}

NC_BIN=$(find_nc 2>/dev/null || true)

nc_listen() {
	if [ "${NC_BIN}" = "busybox" ]; then
		busybox nc -l -s 0.0.0.0 -p "${PORT}"
		return $?
	fi
	if [ -n "${NC_BIN}" ]; then
		"${NC_BIN}" -l -s 0.0.0.0 -p "${PORT}" 2>/dev/null && return 0
		"${NC_BIN}" -l -p "${PORT}" 2>/dev/null && return 0
		"${NC_BIN}" -l "${PORT}" 2>/dev/null && return 0
		if [ -x /mnt/us/usbnet/bin/busybox ]; then
			/mnt/us/usbnet/bin/busybox nc -l -s 0.0.0.0 -p "${PORT}"
			return $?
		fi
	fi
	return 1
}

handle_header_file() {
	# $1 = raw message file (header line + optional payload)
	src=$1
	[ -s "${src}" ] || return 0
	# head -n 1 stops at the first newline; command substitution strips it.
	header=$(head -n 1 "${src}" 2>/dev/null)
	[ -n "${header}" ] || return 0
	set -- ${header}
	magic=$1
	kind=$2
	arg=$3
	if [ "${magic}" != "KM" ]; then
		cp -f "${src}" "${PNGFILE}"
		blit_next
		return 0
	fi
	case "${kind}" in
		QUIT)
			km_log "viewer QUIT"
			request_home
			;;
		PING)
			km_log "viewer PING"
			;;
		BRIGHT)
			km_brightness_set "${arg}"
			;;
		FRAME)
			rawlen=$(printf '%s' "${header}" | wc -c | tr -d ' ')
			skip=$((rawlen + 1))
			count=${arg:-0}
			if [ "${count}" -gt 0 ] 2>/dev/null; then
				dd if="${src}" of="${PNGFILE}" bs=1 skip="${skip}" count="${count}" 2>/dev/null
				blit_next
			fi
			;;
		*)
			km_log "viewer unknown kind=${kind}"
			;;
	esac
}

request_home() {
	rm -f "${KM_RUNFLAG}"
	kill "${POLL_PID}" 2>/dev/null || true
	/bin/sh "${KM_EXT_DIR}/bin/display.sh" stop >/dev/null 2>&1 &
	exit 0
}

blit_next() {
	[ -s "${PNGFILE}" ] || return 1
	FRAME_N=$((FRAME_N + 1))
	if [ "${FRAME_N}" -eq 1 ]; then
		km_freeze_ui
		km_log "first frame: froze UI"
	fi
	date +%s > "${KM_FRAME_STAMP}" 2>/dev/null || true
	flash=0
	wave=${WAVEFORM}
	if [ "${FLASH_EVERY}" -gt 0 ] 2>/dev/null; then
		mod=$((FRAME_N % FLASH_EVERY))
		if [ "${mod}" -eq 0 ]; then
			flash=1
			wave=GC16
		fi
	fi
	if km_blit_image "${PNGFILE}" "${wave}" "${flash}"; then
		km_log "blit frame=${FRAME_N} wave=${wave} flash=${flash} bytes=$(wc -c < "${PNGFILE}" | tr -d ' ')"
	else
		km_log "blit failed frame=${FRAME_N}"
	fi
}

handle_inbox() {
	if [ -f "${KM_INBOX}/quit" ]; then
		rm -f "${KM_INBOX}/quit"
		km_log "inbox QUIT"
		rm -f "${KM_RUNFLAG}"
		/bin/sh "${KM_EXT_DIR}/bin/display.sh" stop >/dev/null 2>&1 &
		return 0
	fi
	if [ -f "${KM_INBOX}/brightness" ]; then
		n=$(cat "${KM_INBOX}/brightness" 2>/dev/null | tr -d ' \n')
		rm -f "${KM_INBOX}/brightness"
		km_brightness_set "${n}"
	fi
	if [ -f "${KM_INBOX}/frame.png" ]; then
		mv -f "${KM_INBOX}/frame.png" "${PNGFILE}" 2>/dev/null || cp -f "${KM_INBOX}/frame.png" "${PNGFILE}"
		rm -f "${KM_INBOX}/frame.png"
		blit_next
	fi
}

# File-drop poller so SSH fallback works even if nc is blocking.
(
	while [ -f "${KM_RUNFLAG}" ]; do
		handle_inbox
		km_wait_ms 200
	done
) &
POLL_PID=$!

if [ -n "${NC_BIN}" ]; then
	km_log "viewer tcp nc=${NC_BIN} :${PORT}"
	while [ -f "${KM_RUNFLAG}" ]; do
		nc_listen > "${MSGFILE}" || {
			km_wait_ms 200
			continue
		}
		[ -f "${KM_RUNFLAG}" ] || break
		handle_header_file "${MSGFILE}"
	done
else
	km_log "viewer: no nc, file inbox only (${KM_INBOX})"
	while [ -f "${KM_RUNFLAG}" ]; do
		km_wait_ms 400
	done
fi

kill "${POLL_PID}" 2>/dev/null || true
km_log "viewer exit frames=${FRAME_N}"
exit 0
