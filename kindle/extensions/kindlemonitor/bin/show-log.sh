#!/bin/sh
# Show the last lines of the Kindle Monitor log on the e-ink panel.

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config

LOG=${KM_LOG}
if [ ! -f "${LOG}" ]; then
	LOG=/var/tmp/kindlemonitor.log
fi

if [ ! -f "${LOG}" ]; then
	km_say "Kindle Monitor
no log yet"
	exit 0
fi

tail -n 12 "${LOG}" 2>/dev/null | km_print_lines
