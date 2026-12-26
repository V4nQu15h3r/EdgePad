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
sha256sums=('cf9a55c371a2e332fa0ae57d259dcd2f2f5bc03cff9f5ffa525db9cccea8187c'
            '33a004157f0f782cdfa443aa7c34ceda82d570210e51139dd09d92aa44217747'
            '4e05b1f922cc9bf61aece2be1dd03c5f2c54f3f03200aab827202b5d9ac240b4'
            '3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986')

check() {
    cd "$srcdir"
    python3 -IB edgepad.py --demo
}

package() {
    cd "$srcdir"
    python3 -IB stage.py "$pkgdir"
}
