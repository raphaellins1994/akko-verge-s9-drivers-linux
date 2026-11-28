#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULE_SRC="${SCRIPT_DIR}/../data/60-akko-verge-s9.rules"
RULE_DST="/etc/udev/rules.d/60-akko-verge-s9.rules"

if [[ ! -f "${RULE_SRC}" ]]; then
  echo "Error: udev rule not found at ${RULE_SRC}" >&2
  exit 1
fi

echo "Installing Akko Verge S9 udev rules to ${RULE_DST}..."
sudo rm -f /etc/udev/rules.d/99-akko-verge-s9.rules
sudo install -Dm644 "${RULE_SRC}" "${RULE_DST}"
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw --subsystem-match=usb
echo "Done! Permissions updated — click Refresh in Akko Verge S9 Studio."
