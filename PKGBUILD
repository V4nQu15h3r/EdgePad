# Local build from a checked-out EdgePad source tree.
pkgname=edgepad
pkgver=3.2.0beta1
pkgrel=1
pkgdesc="Map single-finger touchpad edge swipes to desktop controls"
arch=('any')
# No upstream license has been selected. This recipe is for a local build.
depends=('python>=3.10' 'python-gobject' 'python-cairo' 'python-pyudev'
         'gtk4' 'libadwaita>=1.4' 'libevdev' 'wireplumber' 'acl' 'sudo' 'systemd>=254')
optdepends=('wmctrl: switch workspaces under Xfce on X11')
source=('edgepad.py' 'stage.py' 'README.md')
sha256sums=('8643c9b8288fa13311b077b1d0f33f0303a2b21fbd39b24f76df087048ff8971'
            '843a8cd1977cbdb32c1d6248ab7ae18459ab2b5af479dc28aa7ffd9d2baaf207'
            '4d088ce1a56114cffde0aa1e8567c38f6c42bac427e78a84eff05f0385f05602')

check() {
    cd "$srcdir"
    python3 -IB edgepad.py --demo
}

package() {
    cd "$srcdir"
    python3 -IB stage.py "$pkgdir"
}
