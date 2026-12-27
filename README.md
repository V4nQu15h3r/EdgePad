# EdgePad

**Four edges, one finger.** Slide along the top of your Linux laptop’s touchpad to change the brightness. Slide down the right side to lower the volume. No keyboard shortcut to remember.

I built this small project on Fedora to see how much I could do without moving my hand off the touchpad. The fun part was making ordinary pointer movement stay ordinary.

![A simulated finger uses each edge, then moves from the centre without firing a shortcut.](docs/gestures.gif)

## What counts as a gesture?

The first contact decides which edge is active. Start in the centre and you can cross an edge without firing a shortcut. Corners are unassigned. A click or second finger cancels detection until you lift.

| Start here | Swipe | Default action |
|---|---|---|
| Top | Left or right | Dim or brighten by 4% per 6 mm |
| Right | Down or up | Lower or raise volume by 3% per 5 mm |
| Bottom | Left or right | Seek back or forward 5 seconds per 9 mm |
| Left | Down or up | Previous or next workspace, once per touch |

Change the strip width from 4 to 12 mm. The left edge can also control playback, tracks or speed, or be switched off. Media actions need a player that exposes the requested MPRIS control.

## Try it without installing

From the extracted project directory, run the simulation with Python 3.10 or newer.

```sh
python3 -I edgepad.py --demo
```

The demo uses synthetic coordinates. It does not open the touchpad or change settings. The animation above uses the same gesture detector with simulated input.

## 3.2 beta 1

| System | Desktop target | Installation | Validation |
|---|---|---|---|
| Fedora Workstation | GNOME 51 | Source installer | Original development environment. Beta tests run on Fedora |
| Ubuntu 24.04 and 26.04 | GNOME | Debian package or source | 86 Python tests, GNOME JS checks and package build passed on 24.04. 26.04 is untested |
| Kali Rolling | Xfce on X11 or GNOME | Same Debian package or source | Package installation and demo passed in a Kali container |
| Arch Linux | GNOME, KDE Plasma 6 or Xfce on X11 | Arch package, local PKGBUILD or source | Native build, installation and demo passed in an Arch container |

The [automated checks](https://github.com/V4nQu15h3r/EdgePad/actions/workflows/build.yml) use simulated input. Real touchpads and live desktop sessions on Ubuntu, Kali and Arch still need testing.

GNOME Shell 46–51 are declared targets for the extension. Desktop APIs vary across releases. Xfce uses system notifications and can switch workspaces through wmctrl on X11. KDE Plasma uses its own pop-ups, brightness service and virtual desktops, with no extension to install. For other sessions, stick to the demo. Virtual mice and external trackpads are outside the current beta.

**Hardware check.** Use a real laptop with exactly one internal type-B multitouch pad. EdgePad requires udev to identify it as an internal touchpad and report both dimensions at 40 mm or more. Setup stops if identification is uncertain. The desktop needs a graphical user session, GTK 4, libadwaita 1.4+, systemd/udev 254+, PipeWire and WirePlumber. The desktop or logind must expose a controllable backlight.

## Install

Choose one method. Run setup from your desktop terminal as your normal account. Quit any earlier EdgePad instance first. Keep the same installation method for upgrades.

**Download a package.** Sign in to GitHub, open the latest successful [package build](https://github.com/V4nQu15h3r/EdgePad/actions/workflows/build.yml) on `main`, and scroll to **Artifacts**. Download `edgepad-deb` for Ubuntu or Kali, or `edgepad-arch` for Arch. Unzip the download and open a terminal in that folder. If the artifacts have expired, use the source instructions below.

### From source on any of the four distributions

```sh
bash install.sh --dry-run
bash install.sh
```

The first command prints the dependency and setup commands. The second uses the distribution’s package manager and installs EdgePad for the current user. If dependencies are already present, use `python3 -I edgepad.py --setup` directly. The installed copy lives in `~/.local/share/edgepad/v3/`.

### Ubuntu and Kali

Use the supplied .deb from its download directory. To build it locally from the source tree, run `bash packaging/build-deb.sh` with Python 3 and dpkg-deb installed, then enter the dist directory.

```sh
sudo apt install ./edgepad_3.2.0~beta1-1_all.deb
edgepad --setup
```

### Arch Linux

From the extracted artifact directory, run the following commands.

```sh
sudo pacman -U ./edgepad-3.2.0beta1-1-any.pkg.tar.zst
edgepad --setup
```

To build locally instead, install the standard base-devel build tools if needed. Run the following from the source directory as your normal user.

```sh
makepkg -si
edgepad --setup
```

For Xfce workspace switching, install the optional `wmctrl` package. The local recipe builds directly from this checkout.

### First launch

1. On GNOME, sign out and back in to load EdgePad Controls. Check that user extensions are enabled.
2. Open **EdgePad** from Applications. If it is already live, press **Stop**.
3. Use **Preview** to check each swipe without changing your desktop. Press **Stop**, adjust the settings, then **Save** and **Start live**.
4. Close the window to keep gestures running. A tray icon appears while gestures are live. Click it to open the settings, and press **Save** to apply changes straight away. GNOME has no tray by default, so open EdgePad from Applications there. **Quit** ends the session. Start at login is configurable.

## What gets access?

- EdgePad opens the selected touchpad read-only. It rejects devices flagged as keyboards or general key devices. It does not need membership of the input group.
- If needed, explicit setup uses sudo to install one udev rule for your numeric user ID and that internal touchpad model. This is a persistent **account-level** read permission. Other processes running under your account can also read that pad, including outside the app. No password is stored.
- Ordinary startup, Live and Preview never request elevation. The desktop controller checks lock state before applying actions. Xfce depends on the screen locker reporting its state to logind or D-Bus.
- Raw coordinates are processed locally. The detector sends gesture events to the controller. There is no telemetry or network service.
- Pointer movement can still accompany a swipe. The optional experimental cursor filter is limited to a 121 × 73 mm PIXA3848 and stays active until removed and you sign in again.

## Check or remove

For a package install, use `edgepad` below. For a source install, substitute `python3 -I ~/.local/share/edgepad/v3/edgepad.py`.

```sh
edgepad --check
```

If two media players are active, set the player prefix shown by the check. If workspace switching is unavailable, try play/pause on the left edge. A missing backlight or player should not prevent volume changes.

Quit EdgePad first. If you installed the optional filter, remove it before uninstalling.

```sh
edgepad --remove-filter
edgepad --uninstall
```

Uninstall removes the per-user integrations and asks for admin access if needed to revoke the rule. Preferences stay in `~/.config/edgepad/`. For packaged installs, finish with `sudo apt remove edgepad` or `sudo pacman -R edgepad`. Sign out and back in to unload desktop integrations. Use `--remove-access` alone to revoke the permission without uninstalling.

## Testing and feedback

Run `bash tests/run.sh` in a Fedora GNOME development environment with the app dependencies, GJS, GNOME Shell schemas and desktop-file-utils. Add `--filter` for the optional libinput Lua simulations. The tests use temporary settings, simulated inputs and mocked desktop calls.

If you try the beta, please include your distro, desktop version, X11 or Wayland, touchpad model and which gestures worked in a GitHub issue. Avoid sharing raw input recordings or personal identifiers.

## License

Copyright © 2026 EdgePad contributors.

EdgePad is free software under the [GNU General Public License, version 3 only](LICENSE) (`GPL-3.0-only`). You can use, study, modify and share it under those terms. EdgePad comes without a warranty.

The Ubuntu, Kali and Arch packages include the full license in `/usr/share/doc/edgepad/copyright`.
