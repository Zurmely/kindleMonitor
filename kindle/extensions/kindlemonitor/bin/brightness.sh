#!/bin/sh
# Front-light control for Kindle 11th Generation (2022).
# Usage:
#   brightness.sh           print current
#   brightness.sh get
#   brightness.sh set N     0-24
#   brightness.sh up
#   brightness.sh down
#
# Mac equivalent over SSH:
#   ssh root@192.168.15.244 /mnt/us/extensions/kindlemonitor/bin/brightness.sh set 16

KM_EXT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "${KM_EXT_DIR}/lib/common.sh"

km_load_config

STEP=2
MAX=24
MIN=0

cur=$(km_brightness_get 2>/dev/null || echo 0)
[ -n "${cur}" ] || cur=0

cmd=${1:-get}
arg=${2:-}

case "${cmd}" in
	get|"")
		echo "${cur}"
		km_overlay "Brightness ${cur}"
		;;
	set)
		km_brightness_set "${arg}"
		echo "$(km_brightness_get 2>/dev/null || echo "${arg}")"
		km_overlay "Brightness ${arg}"
		;;
	up)
		n=$((cur + STEP))
		[ "${n}" -gt "${MAX}" ] && n=${MAX}
		km_brightness_set "${n}"
		echo "${n}"
		km_overlay "Brightness ${n}"
		;;
	down)
		n=$((cur - STEP))
		[ "${n}" -lt "${MIN}" ] && n=${MIN}
		km_brightness_set "${n}"
		echo "${n}"
		km_overlay "Brightness ${n}"
		;;
	*)
		echo "Usage: $0 [get|set N|up|down]" >&2
		exit 2
		;;
esac
