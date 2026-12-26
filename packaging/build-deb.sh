#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/package/DEBIAN" dist
python3 -IB stage.py "$tmp/package"
cat > "$tmp/package/DEBIAN/control" <<EOF
Package: edgepad
Version: 3.2.0~beta1-1
Architecture: all
Section: utils
Priority: optional
Maintainer: EdgePad contributors <edgepad@localhost.invalid>
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, python3-cairo, python3-pyudev, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.4), libevdev2, udev (>= 254), acl, sudo, wireplumber
Recommends: wmctrl
Installed-Size: $(du -sk "$tmp/package/usr" | cut -f1)
Description: Control Linux desktops from the edges of a touchpad
 EdgePad maps single-finger swipes to brightness, volume, media and
 workspaces on GNOME and Xfce. Run edgepad --setup as your desktop user.
EOF
if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "$tmp/package/usr/share/applications/"*.desktop
fi
dpkg-deb --root-owner-group --build "$tmp/package" dist/edgepad_3.2.0~beta1-1_all.deb
