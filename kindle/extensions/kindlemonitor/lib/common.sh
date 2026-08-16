# Shared helpers for Kindle Monitor. Sourced by bin/*.sh (busybox ash).
# Defaults match Kindle 11th Generation (2022). Override WIDTH/HEIGHT in ../config.

KM_LIB_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ -z "${KM_EXT_DIR:-}" ]; then
	if [ -f "${KM_LIB_DIR}/config.xml" ]; then
		KM_EXT_DIR=${KM_LIB_DIR}
	else
		KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
		if [ -f "${KM_EXT_DIR}/../config.xml" ]; then
			KM_EXT_DIR=$(CDPATH= cd -- "${KM_EXT_DIR}/.." && pwd)
		fi
	fi
fi

KM_CONFIG_FILE="${KM_EXT_DIR}/config"
KM_LOG_DIR="/mnt/us/extensions/kindlemonitor"
KM_LOG="${KM_LOG_DIR}/kindlemonitor.log"
KM_STATE="/var/tmp/kindlemonitor.state"
KM_LOCK="/var/tmp/kindlemonitor.lock"
KM_VIEWER_PID="/var/tmp/kindlemonitor.viewer.pid"
KM_WATCHDOG_PID="/var/tmp/kindlemonitor.watchdog.pid"
KM_RUNFLAG="/var/tmp/kindlemonitor.run"
KM_STOPPING="/var/tmp/kindlemonitor.stopping"
KM_FRAME_STAMP="/var/tmp/kindlemonitor.frame"
KM_STAGE_DIR="/var/tmp/kindlemonitor"
KM_INBOX="${KM_STAGE_DIR}/inbox"
KM_MAX_LOG_BYTES=65536
# Freeze these for extra-display. Never stop the lab126_gui upstart job:
# that caused a Critical E3 / blank Home when USB dropped and SSH died.
KM_UI_PROCS="cvm awesome pillow kppmainapp kppmainappd appmd"

km_ensure_log_dir() {
	if [ ! -d "${KM_LOG_DIR}" ]; then
		mkdir -p "${KM_LOG_DIR}" 2>/dev/null || KM_LOG="/var/tmp/kindlemonitor.log"
	fi
}

km_log() {
	km_ensure_log_dir
	ts=$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo now)
	echo "${ts} $*" >> "${KM_LOG}" 2>/dev/null || true
}

km_trim_log() {
	[ -f "${KM_LOG}" ] || return 0
	sz=$(wc -c < "${KM_LOG}" 2>/dev/null | tr -d ' ')
	[ -n "${sz}" ] || return 0
	if [ "${sz}" -gt "${KM_MAX_LOG_BYTES}" ]; then
		tail -c $((KM_MAX_LOG_BYTES / 2)) "${KM_LOG}" > "${KM_LOG}.tmp" 2>/dev/null && \
			mv "${KM_LOG}.tmp" "${KM_LOG}"
	fi
}

km_load_config() {
	WIDTH=1072
	HEIGHT=1448
	PORT=9100
	WAVEFORM=A2
	FLASH_EVERY=20
	FBINK=
	DITHER=0
	if [ -f "${KM_CONFIG_FILE}" ]; then
		# shellcheck disable=SC1090
		. "${KM_CONFIG_FILE}"
	fi
}

km_wait_ms() {
	ms=${1:-250}
	if command -v usleep >/dev/null 2>&1; then
		usleep $((ms * 1000)) 2>/dev/null || sleep 1
	else
		sleep 1
	fi
}

km_init_type() {
	if [ -d /etc/upstart ]; then
		echo upstart
	else
		echo sysv
	fi
}

km_find_fbink() {
	p=
	for p in \
		"${FBINK:-}" \
		/mnt/us/libkh/bin/fbink \
		"${KM_EXT_DIR}/bin/fbink" \
		"${KM_STAGE_DIR}/bin/fbink" \
		/mnt/us/koreader/fbink \
		/mnt/us/fbink \
		/usr/bin/fbink
	do
		[ -n "${p}" ] || continue
		if [ -x "${p}" ]; then
			echo "${p}"
			return 0
		fi
	done
	return 1
}

km_find_eips() {
	for p in /usr/sbin/eips /usr/bin/eips eips; do
		if command -v "${p}" >/dev/null 2>&1 || [ -x "${p}" ]; then
			command -v "${p}" 2>/dev/null || echo "${p}"
			return 0
		fi
	done
	return 1
}

km_stage_fbink() {
	fb=$(km_find_fbink 2>/dev/null || true)
	[ -n "${fb}" ] || return 1
	mkdir -p "${KM_STAGE_DIR}/bin" 2>/dev/null || true
	if [ "${fb}" != "${KM_STAGE_DIR}/bin/fbink" ]; then
		cp -f "${fb}" "${KM_STAGE_DIR}/bin/fbink" 2>/dev/null || true
		chmod 755 "${KM_STAGE_DIR}/bin/fbink" 2>/dev/null || true
	fi
	if [ -x "${KM_STAGE_DIR}/bin/fbink" ]; then
		echo "${KM_STAGE_DIR}/bin/fbink"
		return 0
	fi
	echo "${fb}"
}

km_gui_is_up() {
	for p in kppmainapp cvm awesome; do
		if killall -0 "${p}" 2>/dev/null; then
			return 0
		fi
	done
	return 1
}

km_unfreeze_ui() {
	for p in ${KM_UI_PROCS} volumd; do
		killall -CONT "${p}" 2>/dev/null || true
	done
	lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null || true
}

km_freeze_ui() {
	# Pause chrome only. USBNetwork / dropbear / upstart stay alive.
	lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null || true
	for p in ${KM_UI_PROCS}; do
		killall -STOP "${p}" 2>/dev/null || true
	done
}

km_restore_gui() {
	km_unfreeze_ui
	# Safety net if freeze left the UI wedged, or an older session used
	# `stop lab126_gui`. Do not reboot here.
	if [ "$(km_init_type)" = "sysv" ]; then
		/etc/init.d/framework start >/dev/null 2>&1 || true
	else
		start lab126_gui >/dev/null 2>&1 || true
		start framework >/dev/null 2>&1 || true
	fi
	km_wait_ms 800
	km_unfreeze_ui
	lipc-set-prop com.lab126.appmgrd start app://com.lab126.booklet.home 2>/dev/null || true
	lipc-set-prop com.lab126.appmgrd start app://com.lab126.KPPMainApp 2>/dev/null || true
}

km_overlay() {
	fbink=$(km_find_fbink 2>/dev/null || true)
	eips=$(km_find_eips 2>/dev/null || true)
	if [ -n "${fbink}" ]; then
		"${fbink}" -q -y 1 "$*" 2>/dev/null || "${fbink}" -q "$*" 2>/dev/null || true
		return 0
	fi
	if [ -n "${eips}" ]; then
		"${eips}" 0 1 "$*" 2>/dev/null || true
		return 0
	fi
	return 1
}

km_print_lines() {
	fbink=$(km_find_fbink 2>/dev/null || true)
	eips=$(km_find_eips 2>/dev/null || true)
	y=0
	if [ -n "${fbink}" ]; then
		"${fbink}" -c -q 2>/dev/null || true
		while IFS= read -r line || [ -n "${line}" ]; do
			"${fbink}" -q -y "${y}" "${line}" 2>/dev/null || "${fbink}" -q "${line}" 2>/dev/null || true
			y=$((y + 1))
		done
		return 0
	fi
	if [ -n "${eips}" ]; then
		"${eips}" -c 2>/dev/null || true
		while IFS= read -r line || [ -n "${line}" ]; do
			"${eips}" 0 "${y}" "${line}" 2>/dev/null || true
			y=$((y + 1))
		done
		return 0
	fi
	return 1
}

km_say() {
	printf '%s\n' "$*" | km_print_lines
}

km_blit_image() {
	wave=${2:-DU}
	flash=${3:-0}
	fbink=$(km_find_fbink 2>/dev/null || true)
	eips=$(km_find_eips 2>/dev/null || true)
	if [ -n "${fbink}" ]; then
		if [ "${flash}" = "1" ]; then
			if [ "${DITHER:-0}" = "1" ]; then
				"${fbink}" -g "file=${1},dither" -W "${wave}" -f -q
			else
				"${fbink}" -g "file=${1}" -W "${wave}" -f -q
			fi
		else
			if [ "${DITHER:-0}" = "1" ]; then
				"${fbink}" -g "file=${1},dither" -W "${wave}" -q
			else
				"${fbink}" -g "file=${1}" -W "${wave}" -q
			fi
		fi
		return $?
	fi
	if [ -n "${eips}" ]; then
		"${eips}" -g "${1}"
		return $?
	fi
	return 1
}

# Front light on Kindle 11th gen 2022: powerd flIntensity, typically 0-24.
km_brightness_get() {
	v=$(lipc-get-prop com.lab126.powerd flIntensity 2>/dev/null || true)
	if [ -n "${v}" ]; then
		echo "${v}"
		return 0
	fi
	for f in /sys/class/backlight/*/brightness; do
		[ -f "${f}" ] || continue
		cat "${f}" 2>/dev/null
		return 0
	done
	echo ""
	return 1
}

km_brightness_set() {
	n=$1
	[ -n "${n}" ] || return 1
	if [ "${n}" -lt 0 ] 2>/dev/null; then n=0; fi
	if [ "${n}" -gt 24 ] 2>/dev/null; then n=24; fi
	if lipc-set-prop com.lab126.powerd flIntensity "${n}" 2>/dev/null; then
		km_log "brightness flIntensity=${n}"
		return 0
	fi
	if lipc-set-prop -i com.lab126.powerd flIntensity "${n}" 2>/dev/null; then
		km_log "brightness flIntensity(-i)=${n}"
		return 0
	fi
	for f in /sys/class/backlight/*/brightness; do
		[ -f "${f}" ] || continue
		echo "${n}" > "${f}" 2>/dev/null || continue
		km_log "brightness sysfs ${f}=${n}"
		return 0
	done
	km_log "brightness set failed n=${n}"
	return 1
}

km_copy_log_to_us() {
	[ -f "${KM_LOG}" ] || return 0
	if [ -d /mnt/us/extensions/kindlemonitor ]; then
		cp -f "${KM_LOG}" /mnt/us/extensions/kindlemonitor/kindlemonitor.log 2>/dev/null || true
	fi
}
