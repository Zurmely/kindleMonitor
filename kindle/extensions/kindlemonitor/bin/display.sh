#!/bin/sh
# Enter or leave extra-display mode.
# Usage: display.sh start|stop|status
#
# start: freeze Amazon chrome (do not stop lab126_gui), daemonize viewer.
# stop:  kill the viewer and return to Kindle Home (not a reboot).

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config
km_trim_log

usage() {
	echo "Usage: $0 start|stop|status" >&2
	exit 2
}

write_state() {
	cat > "${KM_STATE}" <<EOF
INIT_TYPE=${INIT_TYPE}
STOPPED_FRAMEWORK=${STOPPED_FRAMEWORK}
STOPPED_AWESOME=${STOPPED_AWESOME}
STOPPED_CVM=${STOPPED_CVM}
PREVENTED_SCREENSAVER=${PREVENTED_SCREENSAVER}
STARTED_AT=$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null || echo now)
EOF
}

read_state() {
	INIT_TYPE=
	STOPPED_FRAMEWORK=no
	STOPPED_AWESOME=no
	STOPPED_CVM=no
	PREVENTED_SCREENSAVER=no
	[ -f "${KM_STATE}" ] || return 1
	# shellcheck disable=SC1090
	. "${KM_STATE}"
	return 0
}

prevent_screensaver() {
	if lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null; then
		PREVENTED_SCREENSAVER=yes
		km_log "preventScreenSaver=1"
	else
		PREVENTED_SCREENSAVER=no
		km_log "preventScreenSaver failed"
	fi
}

allow_screensaver() {
	lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null || true
}

start_viewer() {
	mkdir -p "${KM_INBOX}" "${KM_STAGE_DIR}/bin" 2>/dev/null || true
	touch "${KM_RUNFLAG}"
	km_stage_fbink >/dev/null || true
	# Leftover nc on :9100 accepts Mac frames and never draws them.
	killall viewer.sh 2>/dev/null || true
	killall nc 2>/dev/null || true
	km_wait_ms 150
	viewer="${KM_EXT_DIR}/bin/viewer.sh"
	if [ ! -x "${viewer}" ]; then
		chmod 755 "${viewer}" 2>/dev/null || true
	fi
	# Re-exec outside KUAL so a later UI freeze cannot kill the listener.
	if command -v setsid >/dev/null 2>&1; then
		setsid /bin/sh "${viewer}" </dev/null >/dev/null 2>&1 &
	else
		/bin/sh "${viewer}" </dev/null >/dev/null 2>&1 &
	fi
	echo $! > "${KM_VIEWER_PID}"
	km_log "viewer spawned pid=$(cat "${KM_VIEWER_PID}" 2>/dev/null)"
}

start_watchdog() {
	wd="${KM_EXT_DIR}/bin/watchdog.sh"
	if [ ! -x "${wd}" ]; then
		chmod 755 "${wd}" 2>/dev/null || true
	fi
	if command -v setsid >/dev/null 2>&1; then
		setsid /bin/sh "${wd}" </dev/null >/dev/null 2>&1 &
	else
		/bin/sh "${wd}" </dev/null >/dev/null 2>&1 &
	fi
	echo $! > "${KM_WATCHDOG_PID}"
	km_log "watchdog spawned pid=$(cat "${KM_WATCHDOG_PID}" 2>/dev/null)"
}

kill_watchdog() {
	if [ -f "${KM_WATCHDOG_PID}" ]; then
		wpid=$(cat "${KM_WATCHDOG_PID}" 2>/dev/null)
		if [ -n "${wpid}" ] && [ "${wpid}" != "$$" ]; then
			kill -TERM "${wpid}" 2>/dev/null || true
		fi
		rm -f "${KM_WATCHDOG_PID}"
	fi
	killall watchdog.sh 2>/dev/null || true
}

kill_viewer() {
	rm -f "${KM_RUNFLAG}"
	if [ -f "${KM_VIEWER_PID}" ]; then
		rpid=$(cat "${KM_VIEWER_PID}" 2>/dev/null)
		if [ -n "${rpid}" ] && [ "${rpid}" != "$$" ]; then
			kill -USR1 "${rpid}" 2>/dev/null || true
			km_wait_ms 200
			# Viewer daemonizes twice (setsid); also reap children by pid file / name.
			kill -TERM "${rpid}" 2>/dev/null || true
			killall viewer.sh 2>/dev/null || true
			km_wait_ms 150
			kill -KILL "${rpid}" 2>/dev/null || true
			km_log "killed viewer pid ${rpid}"
		fi
		rm -f "${KM_VIEWER_PID}"
	else
		killall viewer.sh 2>/dev/null || true
	fi
}

do_start() {
	if [ -f "${KM_STATE}" ] && [ -f "${KM_RUNFLAG}" ]; then
		km_log "display mode already active"
		printf '%s\n' "Kindle Monitor
extra display
waiting on :${PORT}
USB 192.168.15.244" | km_print_lines
		return 0
	fi

	INIT_TYPE=$(km_init_type)
	STOPPED_FRAMEWORK=no
	STOPPED_AWESOME=no
	STOPPED_CVM=no
	PREVENTED_SCREENSAVER=no

	km_log "start display mode init=${INIT_TYPE} port=${PORT} panel=${WIDTH}x${HEIGHT}"
	km_say "Kindle Monitor
freezing UI..."

	# Never `stop lab126_gui`: that job dying caused Critical E3 / blank Home
	# when USB dropped and there was no SSH left to start it again.
	trap '' TERM

	STOPPED_FRAMEWORK=no
	STOPPED_AWESOME=yes
	STOPPED_CVM=yes
	PREVENTED_SCREENSAVER=yes
	write_state

	prevent_screensaver
	start_viewer
	start_watchdog
	# Do not freeze here. Freezing with no Mac frames left a blank
	# panel and no KUAL. Viewer freezes on the first real frame.
	km_log "viewer listening; UI still running until first frame"

	write_state
	trap - TERM
	km_log "display mode ready"
	return 0
}

do_stop() {
	if ! read_state; then
		km_log "stop: no state file, restoring anyway"
		INIT_TYPE=$(km_init_type)
		STOPPED_FRAMEWORK=yes
		STOPPED_AWESOME=yes
		STOPPED_CVM=yes
		PREVENTED_SCREENSAVER=yes
	fi

	touch "${KM_STOPPING}"

	km_log "stop display mode init=${INIT_TYPE}"
	km_overlay "Returning to Home..."

	kill_watchdog
	kill_viewer
	km_restore_gui

	waitn=0
	while [ "${waitn}" -lt 20 ]; do
		km_unfreeze_ui
		if km_gui_is_up; then
			km_log "stop: GUI process is up"
			break
		fi
		if [ "${waitn}" -eq 8 ]; then
			km_log "stop: GUI not up yet, starting lab126_gui again"
			start lab126_gui >/dev/null 2>&1 || true
			/etc/init.d/framework start >/dev/null 2>&1 || true
		fi
		km_wait_ms 400
		waitn=$((waitn + 1))
	done

	if ! km_gui_is_up; then
		km_log "stop: GUI failed to return"
		km_overlay "Home failed. Hold power 40s to reboot."
	fi

	if [ "${PREVENTED_SCREENSAVER}" = "yes" ]; then
		allow_screensaver
		km_log "preventScreenSaver=0"
	fi

	rm -f "${KM_STATE}" "${KM_RUNFLAG}" "${KM_STOPPING}" "${KM_FRAME_STAMP}"
	# Do not fbink -c here: wiping before Home paints left a blank panel.
	km_copy_log_to_us
	km_log "display mode stopped"
	return 0
}

do_status() {
	if [ -f "${KM_STATE}" ] || [ -f "${KM_RUNFLAG}" ]; then
		echo "display mode: active"
		[ -f "${KM_STATE}" ] && cat "${KM_STATE}"
	else
		echo "display mode: inactive"
	fi
	echo "init: $(km_init_type)"
	echo "panel: ${WIDTH}x${HEIGHT}"
	echo "port: ${PORT}"
	echo "fbink: $(km_find_fbink 2>/dev/null || echo none)"
	echo "brightness: $(km_brightness_get 2>/dev/null || echo unknown)"
	echo "runflag: $([ -f "${KM_RUNFLAG}" ] && echo yes || echo no)"
	printf '%s\n' "Kindle Monitor
$([ -f "${KM_RUNFLAG}" ] && echo active || echo inactive)
panel ${WIDTH}x${HEIGHT}
bright $(km_brightness_get 2>/dev/null || echo ?)" | km_print_lines
}

cmd=${1:-}
case "${cmd}" in
	start) do_start ;;
	stop) do_stop ;;
	status) do_status ;;
	*) usage ;;
esac
