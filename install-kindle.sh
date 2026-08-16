#!/bin/sh
# Copy the KUAL extension onto a mounted Kindle and remove leftover
# kindleMonitor files from earlier attempts. Does not touch books,
# MRInstaller, libkh, or other unrelated extensions.

set -e

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SRC="${ROOT}/kindle/extensions/kindlemonitor"

KINDLE=${1:-}
if [ -z "${KINDLE}" ]; then
	for cand in /Volumes/Kindle /Volumes/KINDLE /Volumes/Internal\ Storage; do
		if [ -d "${cand}/extensions" ] || [ -d "${cand}/documents" ]; then
			KINDLE=${cand}
			break
		fi
	done
fi

if [ -z "${KINDLE}" ] || [ ! -d "${KINDLE}" ]; then
	echo "No mounted Kindle found. Plug it in (USB mass storage), wait for Finder," >&2
	echo "then: $0 /Volumes/Kindle" >&2
	exit 1
fi

echo "Kindle volume: ${KINDLE}"

# Obsolete kindleMonitor leftovers (not books, not other KUAL extensions).
if [ -d "${KINDLE}/extensions/kindlemonitor" ]; then
	echo "Removing old extensions/kindlemonitor"
	rm -rf "${KINDLE}/extensions/kindlemonitor"
fi
if [ -d "${KINDLE}/kindlemonitor" ]; then
	echo "Removing leftover /kindlemonitor (SLOT.BIN storage transport)"
	rm -rf "${KINDLE}/kindlemonitor"
fi
for f in \
	"${KINDLE}/kindlemonitor-last.log" \
	"${KINDLE}/kindlemonitor-probe.txt" \
	"${KINDLE}/kindlemonitor.log"
do
	if [ -e "${f}" ]; then
		echo "Removing $(basename "${f}")"
		rm -f "${f}"
	fi
done

mkdir -p "${KINDLE}/extensions"
echo "Installing KUAL extension → ${KINDLE}/extensions/kindlemonitor"
# FAT/exFAT userstore: don't emit AppleDouble sidecar files.
COPYFILE_DISABLE=1 cp -R "${SRC}" "${KINDLE}/extensions/kindlemonitor"

# Drop macOS AppleDouble files if they appeared anyway.
find "${KINDLE}/extensions/kindlemonitor" \( -name '._*' -o -name '.DS_Store' \) -delete 2>/dev/null || true

chmod 755 "${KINDLE}/extensions/kindlemonitor/bin/"*.sh
# KUAL runs these from /mnt/us; ensure Unix line endings.
if command -v perl >/dev/null 2>&1; then
	perl -pi -e 's/\r\n/\n/g' \
		"${KINDLE}/extensions/kindlemonitor/bin/"*.sh \
		"${KINDLE}/extensions/kindlemonitor/lib/"*.sh \
		"${KINDLE}/extensions/kindlemonitor/config" \
		"${KINDLE}/extensions/kindlemonitor/menu.json" \
		"${KINDLE}/extensions/kindlemonitor/config.xml"
fi

# FAT userstore often recreates AppleDouble on chmod; strip again.
if command -v dot_clean >/dev/null 2>&1; then
	dot_clean -m "${KINDLE}/extensions/kindlemonitor" 2>/dev/null || true
fi
find "${KINDLE}/extensions/kindlemonitor" \( -name '._*' -o -name '.DS_Store' \) -delete 2>/dev/null || true

echo
echo "Installed. Eject the Kindle, then on the device:"
echo "  KUAL → Kindle Monitor → Start extra display"
echo "USBNetwork is still required for the Mac to push frames (see README)."
echo "FBInk will be picked up from /mnt/us/libkh/bin/fbink if present."
