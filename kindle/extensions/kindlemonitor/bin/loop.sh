#!/bin/sh
# Simple extra-display: poll a PNG and blit with FBInk. No TCP, no nc.
# Mac copies frame.png here over SSH. Stop by removing KM_RUNFLAG.

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config
km_stage_fbink >/dev/null || true

FRAME="${KM_EXT_DIR}/run/frame.png"
mkdir -p "${KM_EXT_DIR}/run" 2>/dev/null || true
touch "${KM_RUNFLAG}"
echo "$$" > "${KM_VIEWER_PID}"
km_log "loop start pid=$$ file=${FRAME}"

FROZE=0
LAST=

while [ -f "${KM_RUNFLAG}" ]; do
	if [ -s "${FRAME}" ]; then
		now=$(ls -l "${FRAME}" 2>/dev/null)
		if [ "${now}" != "${LAST}" ]; then
			LAST=${now}
			if [ "${FROZE}" -eq 0 ]; then
				km_freeze_ui
				FROZE=1
				km_log "loop first frame: froze UI"
			fi
			if km_blit_image "${FRAME}" "${WAVEFORM}" 0; then
				km_log "loop blit ok"
			else
				km_log "loop blit failed"
			fi
		fi
	fi
	km_wait_ms 400
done

if [ "${FROZE}" -eq 1 ]; then
	km_unfreeze_ui
	km_restore_gui
fi
rm -f "${KM_VIEWER_PID}"
km_log "loop exit"
exit 0
