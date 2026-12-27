#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 EdgePad contributors
# User installation from source. No automatic downloads outside distro packages.
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
  --dry-run) dry=1 ;;
  '') dry=0 ;;
  *) echo "Usage: ./install.sh [--dry-run [fedora|ubuntu|kali|arch]]" >&2; exit 2 ;;
esac
if (( !dry && (EUID == 0 || $# != 0) )); then
    echo "Run ./install.sh as your normal desktop user." >&2; exit 1
fi
. /etc/os-release
distro=$ID
if (( dry )); then distro=${2:-$ID}; fi
case "$distro" in
  ubuntu|kali)
    deps=(sudo apt-get install python3 python3-gi python3-gi-cairo python3-cairo python3-pyudev
         gir1.2-gtk-4.0 gir1.2-adw-1 libevdev2 wireplumber acl udev) ;;
  arch)
    deps=(sudo pacman -S --needed python python-gobject python-cairo python-pyudev
          gtk4 libadwaita libevdev wireplumber acl systemd) ;;
  fedora)
    deps=(sudo dnf install python3 python3-gobject python3-cairo python3-pyudev
          gtk4 libadwaita libevdev wireplumber acl systemd-udev) ;;
  *) echo "No dependency recipe for $distro. See README.md." >&2; exit 1 ;;
esac
desktop=${XDG_CURRENT_DESKTOP:-}
if [[ ${desktop^^} == *XFCE* ]]; then deps+=(wmctrl); fi
printf 'Dependency command for %s\n' "$distro"
printf '%q ' "${deps[@]}"; printf '\n'
if (( dry )); then
    echo '/usr/bin/python3 -I edgepad.py --setup'
    exit
fi
case ":${desktop^^}:" in
  *:GNOME:*|*:KDE:*|*:XFCE:*|*:XFCE4:*) ;;
  *) echo 'Run from GNOME, KDE Plasma or Xfce.' >&2; exit 1 ;;
esac
if [[ -f /usr/lib/edgepad/edgepad.py ]]; then
    echo "The packaged app is already installed. Run edgepad --setup instead." >&2; exit 1
fi
"${deps[@]}"
exec /usr/bin/python3 -I edgepad.py --setup
