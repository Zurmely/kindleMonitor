#!/bin/sh
# Unconditionally restore Kindle Home. Safe to run from KUAL when extra
# display left the UI frozen or blank. Does not reboot.

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config
km_log "emergency-home"
exec /bin/sh "${KM_EXT_DIR}/bin/display.sh" stop
