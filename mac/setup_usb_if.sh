#!/bin/sh
# Assign 192.168.15.201/24 to the USB RNDIS / CDC Ethernet gadget
# that appears when USBNetwork is enabled on the Kindle.
# Usage: sudo ./setup_usb_if.sh

set -e

KINDLE_NET=192.168.15
HOST_IP=192.168.15.201
MASK=255.255.255.0

if [ "$(id -u)" -ne 0 ]; then
	echo "Run with sudo: sudo $0" >&2
	exit 1
fi

# Prefer an interface that already has a 192.168.15.* address.
found=
for ifc in $(ifconfig -l); do
	case "${ifc}" in
		lo0|bridge*|utun*|awdl*|llw*|gif*|stf*|anpi*|ap*) continue ;;
	esac
	addr=$(ifconfig "${ifc}" 2>/dev/null | awk '/inet / {print $2; exit}')
	case "${addr}" in
		${KINDLE_NET}.*)
			found=${ifc}
			break
			;;
	esac
done

# Otherwise pick a USB Ethernet / RNDIS-looking NIC without an IPv4 address.
if [ -z "${found}" ]; then
	for ifc in $(ifconfig -l); do
		case "${ifc}" in
			en[0-9]*)
				;;
			*)
				continue
				;;
		esac
		# Skip Wi-Fi / built-in that already have a normal LAN address.
		addr=$(ifconfig "${ifc}" 2>/dev/null | awk '/inet / {print $2; exit}')
		status=$(ifconfig "${ifc}" 2>/dev/null | awk '/status: / {print $2; exit}')
		if [ -z "${addr}" ] && [ "${status}" = "active" ]; then
			# Heuristic: extra enX that came up with the Kindle plugged in.
			found=${ifc}
		fi
	done
fi

if [ -z "${found}" ]; then
	echo "No candidate USB ethernet interface found." >&2
	echo "Plug the Kindle in with USBNetwork enabled, then:" >&2
	echo "  ifconfig -l" >&2
	echo "  networksetup -listallhardwareports" >&2
	echo "Look for 'RNDIS', 'CDC', 'USB Ethernet', or a new enX." >&2
	echo "Then: sudo ifconfig enX ${HOST_IP} netmask ${MASK}" >&2
	exit 1
fi

echo "Configuring ${found} -> ${HOST_IP}/${MASK}"
ifconfig "${found}" "${HOST_IP}" netmask "${MASK}"
echo "Kindle should be at 192.168.15.244"
echo "Test: ping -c 1 192.168.15.244 && ssh root@192.168.15.244"
