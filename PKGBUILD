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
sha256sums=('1794075967e832c97b48c78af1f47f505b96385f8319d9a1401684d807e456c8'
            '33a004157f0f782cdfa443aa7c34ceda82d570210e51139dd09d92aa44217747'
            'dd8eccd07ee3070332f5e220954c005eab698b02a8883c743de6902fd77f3618'
            '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986')

check() {
    cd "$srcdir"
    python3 -IB edgepad.py --demo
}

package() {
    cd "$srcdir"
    python3 -IB stage.py "$pkgdir"
}
