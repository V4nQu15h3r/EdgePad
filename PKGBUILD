# Local build from a checked-out EdgePad source tree.
pkgname=edgepad
pkgver=3.2.0beta1
pkgrel=1
pkgdesc="Map single-finger touchpad edge swipes to desktop controls"
arch=('any')
license=('GPL-3.0-only')
depends=('python>=3.10' 'python-gobject' 'python-cairo' 'python-pyudev'
         'gtk4' 'libadwaita>=1.4' 'libevdev' 'wireplumber' 'acl' 'sudo' 'systemd>=254')
optdepends=('wmctrl: switch workspaces under Xfce on X11')
source=('edgepad.py' 'stage.py' 'README.md' 'LICENSE')
sha256sums=('f098065174c3956b21d1fe65f2ac6ce4b6b3729087a43243c5d3a24028b0cd8a'
            '33a004157f0f782cdfa443aa7c34ceda82d570210e51139dd09d92aa44217747'
            '52df2e7b14af6aec4c76ea2e09644a8b929cf2e19e28e414656b9570454fb335'
            '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986')

check() {
    cd "$srcdir"
    python3 -IB edgepad.py --demo
}

package() {
    cd "$srcdir"
    python3 -IB stage.py "$pkgdir"
}
