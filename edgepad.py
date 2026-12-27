#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 EdgePad contributors
# EdgePad 3 • Linux desktop application
"""EdgePad 3.2 beta 1 • single-finger touchpad shortcuts for Linux.

Run --demo without hardware or --check to inspect the current session.
Run --setup once from your desktop terminal as your normal user. If needed,
setup asks for admin approval for a device-specific read-only touchpad rule.
Use --remove-access to revoke it. Sign in again to load the GNOME extension.
Preview only reports actions. Close the Live panel to keep gestures running.
"""

import argparse
import ctypes as ct
import errno
import json
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import time

import fcntl
import signal
import stat
import tempfile
import threading
import re
from dataclasses import dataclass, replace, asdict

CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
PREFS = CONFIG_HOME/"edgepad"/"settings-v3.json"
V2_SETTINGS = PREFS.with_name("settings-v2.json")
APPDIR = DATA_HOME/"edgepad"/"v3"
PACKAGED = Path(__file__).resolve() == Path("/usr/lib/edgepad/edgepad.py")
APP_SCRIPT = Path(__file__).resolve() if PACKAGED else APPDIR/"edgepad.py"
APP_ID = "io.github.EdgePad.Control"
APP_ENTRY = DATA_HOME/"applications"/(APP_ID+".desktop")
APP_ICON = DATA_HOME/"icons"/"hicolor"/"scalable"/"apps"/(APP_ID+".svg")
OLD_LOGIN = CONFIG_HOME/"autostart"/"edgepad-v2.desktop"
SAVED_LOGIN = APPDIR/"previous-autostart.txt"
BUS_PATH = "/io/github/EdgePad/Controls"
BUS_IFACE = "io.github.EdgePad.Controls"
LOGIN = CONFIG_HOME/"autostart"/"edgepad-v3.desktop"
FILTER = CONFIG_HOME/"libinput"/"plugins"/"91-edgepad-pixa3848.lua"
UUID = "edgepad-controls@edgepad.local"
EXT = DATA_HOME/"gnome-shell"/"extensions"/UUID
WPCTL = "/usr/bin/wpctl"
SINK = "@DEFAULT_AUDIO_SINK@"
LEFT = ("off", "playback", "tracks", "speed", "workspace")
LEFT_NAMES = ("Off", "Play / pause", "Next / previous", "Playback speed", "Workspaces")
STEPS = {"brightness": (6, 4, "%"), "volume": (5, 3, "%"), "seek": (9, 5, " s"),
         "tracks": (12, 1, ""), "playback": (12, 1, ""), "speed": (12, 25, "%"), "workspace": (14, 1, "")}
LABEL = {"brightness": "Top     Brightness", "volume": "Right   Volume", "seek": "Bottom  Seek",
         "tracks": "Left    Track", "playback": "Left    Playback", "speed": "Left    Speed", "workspace": "Left    Workspace"}
RANGES = {"band": (4,12), "brightness_step": (1,10), "volume_step": (1,8), "seek_step": (1,30)}


@dataclass(frozen=True)
class Settings:
    band: int = 10
    brightness_step: int = 4
    volume_step: int = 3
    seek_step: int = 5
    left: str = "workspace"
    player: str = ""
    feedback: bool = True

    def __post_init__(self):
        for key, (lo, hi) in RANGES.items():
            value = getattr(self, key)
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{key} must be an integer from {lo} to {hi}.")
        if self.left not in LEFT or type(self.feedback) is not bool:
            raise ValueError("Invalid left edge or feedback setting.")
        if not isinstance(self.player, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{0,200}", self.player):
            raise ValueError("Use the player name shown by --check, such as firefox or vlc.")

    def steps(self):
        out = STEPS.copy()
        for key in ("brightness", "volume", "seek"):
            pitch, _, unit = STEPS[key]
            out[key] = pitch, getattr(self, key + "_step"), unit
        return out


def load_prefs():
    if not PREFS.exists():
        return Settings()
    try:
        return Settings(**json.loads(PREFS.read_text()))
    except (ValueError, TypeError) as exc:
        raise RuntimeError(f"Settings error in {PREFS}. Run --reset-settings to restore defaults. {exc}") from None


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".edgepad-", mode="w",
                                     encoding="utf-8", delete=False) as temp:
        temp.write(content)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def save_prefs(prefs):
    write_atomic(PREFS, json.dumps(asdict(prefs), indent=2) + "\n")

class Swipe:
    """Latch the starting edge for the entire contact. Coordinates in mm."""
    def __init__(self, width, height, band=Settings.band, left=Settings.left, steps=None):
        self.w, self.h, self.band = width, height, band
        self.serial = 0
        self.left = left
        self.steps = steps or STEPS
        self.lift()

    def lift(self):
        self.contact = None
        self.blocked = False
        self.edge = None
        self.engaged = False

    def cancel(self):
        self.blocked = True

    def start(self, x, y):
        b = self.band
        # Leave corner squares unassigned. A gesture may still finish there.
        if b < x < self.w - b:
            if y <= b:
                return "brightness"
            if y >= self.h - b:
                return "seek"
        if x >= self.w - b and b < y < self.h - b:
            return "volume"
        if self.left != "off" and x <= b and b < y < self.h - b:
            return self.left
        return None

    def feed(self, contacts, unsafe=False):
        """One complete frame. Each contact is (tracking id, x, y)."""
        if unsafe or len(contacts) > 1:
            self.cancel()
            return
        if not contacts:
            self.lift()
            return
        if self.blocked:
            return
        ident, x, y = contacts[0]
        if not (0 <= x <= self.w and 0 <= y <= self.h):
            self.cancel()
            return
        if self.contact is None:
            self.serial += 1
            self.contact = ident
            self.edge = self.start(x, y)
            self.x0, self.y0 = x, y
            self.anchor = 0
            if not self.edge:
                self.cancel()
            return
        if self.contact != ident:
            self.cancel()
            return
        if self.edge in ("volume", *LEFT[1:]):
            along, cross, depth = self.y0 - y, abs(x - self.x0), self.w - x
            if self.edge != "volume":
                depth = x
        else:
            along, cross = x - self.x0, abs(y - self.y0)
            depth = y if self.edge == "brightness" else self.h - y
        if depth > self.band + 2 or (not self.engaged and cross > 4 and cross * 2 > abs(along)):
            self.cancel()
            return
        pitch, amount, _ = self.steps[self.edge]
        if not self.engaged and abs(along) < max(pitch, 2 * cross):
            return
        ticks = math.trunc((along - self.anchor) / pitch)
        if ticks:
            self.engaged = True
            self.anchor += ticks * pitch
            if self.edge in ("playback", "tracks", "workspace"):
                self.cancel()  # Only one transport command per touch.
                ticks = 1 if ticks > 0 else -1
            return self.serial, self.edge, ticks * amount


def make_swipe(w, h, prefs):
    return Swipe(w, h, prefs.band, prefs.left, prefs.steps())


def describe(edge, delta):
    if edge == "workspace":
        return "Left    " + ("Next workspace" if delta > 0 else "Previous workspace")
    if edge == "playback":
        return "Left    " + ("Play" if delta > 0 else "Pause")
    if edge == "speed":
        return f"Left    Speed   {delta/100:+g}×"
    if edge == "tracks":
        return "Left    " + ("Next track" if delta > 0 else "Previous track")
    return f"{LABEL[edge]:<20} {delta:+d}{STEPS[edge][2]}"

def demo(prefs):
    print("Demo • simulated coordinates only • 121 × 73 mm")
    sw = make_swipe(121, 73, prefs)
    for title, a, b in (
        ("Top, right", (22, 2), (52, 2)),
        ("Bottom, left", (80, 71), (53, 71)),
        ("Right, up", (119, 48), (119, 28)),
        ("Centre to edge", (60, 32), (119, 33)),
        ("Left, down", (2, 20), (2, 50)),
        ("Two fingers", (25, 2), (61, 2)),
    ):
        sw.feed([(1, *a)])
        fingers = [(1, *b)]
        if title == "Two fingers":
            fingers.append((2, 30, 10))
        action = sw.feed(fingers)
        print(f"{title:<21}", describe(*action[1:]) if action else "No action")
        sw.feed([])


def find_pad():
    import pyudev
    choices = []
    for dev in pyudev.Context().list_devices(subsystem="input", ID_INPUT_TOUCHPAD="1"):
        if not dev.sys_name.startswith("event") or not dev.device_node:
            continue
        props = dev.properties
        if props.get("ID_INPUT_KEYBOARD") == "1" or props.get("ID_INPUT_KEY") == "1":
            continue
        if props.get("ID_INPUT_TOUCHPAD_INTEGRATION") == "internal":
            choices.append(dev)
    if len(choices) != 1:
        raise RuntimeError(f"Found {len(choices)} internal touchpads. Need exactly one. No input opened.")
    dev = choices[0]
    w, h = (int(dev.properties.get(f"ID_INPUT_{key}_MM", 0)) for key in ("WIDTH", "HEIGHT"))
    if min(w, h) < 40:
        raise RuntimeError("No reliable touchpad dimensions reported by udev.")
    return dev.device_node, dev.parent.attributes.asstring("name"), w, h, dev.device_number


PAD_NAME = "PIXA3848:00 093A:3848 Touchpad"
# Match physical hardware and udev's device type, even if event numbers change.
PAD_RULE = r"""# EdgePad 3 • read-only access to the built-in PIXA3848 touchpad
ACTION=="add|change", SUBSYSTEM=="input", KERNEL=="event[0-9]*", \
  ENV{ID_INPUT_TOUCHPAD}=="1", ENV{ID_INPUT_TOUCHPAD_INTEGRATION}=="internal", \
  ENV{ID_INPUT_KEYBOARD}!="1", ENV{ID_INPUT_KEY}!="1", ENV{ID_BUS}=="i2c", \
  ATTRS{name}=="PIXA3848:00 093A:3848 Touchpad", ATTRS{id/vendor}=="093a", ATTRS{id/product}=="3848", \
  RUN+="/usr/bin/setfacl -m u:@UID@:r-- $env{DEVNAME}"
"""


def open_pad(device):
    node, _, _, _, number = device
    if not re.fullmatch(r"/dev/input/event[0-9]+", node):
        raise RuntimeError("Invalid touchpad path.")
    try:
        fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise RuntimeError(f"{node} is unavailable. Use a local desktop terminal.") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISCHR(info.st_mode) or info.st_rdev != number or os.major(number) != 13:
            raise RuntimeError("Device identity changed. Run the check again.")
        flags = set(Path(f"/run/udev/data/c13:{os.minor(number)}").read_bytes().splitlines())
        if not {b"E:ID_INPUT_TOUCHPAD=1", b"E:ID_INPUT_TOUCHPAD_INTEGRATION=internal"} <= flags:
            raise RuntimeError("Not an internal touchpad.")
        if flags & {b"E:ID_INPUT_KEYBOARD=1", b"E:ID_INPUT_KEY=1"}:
            raise RuntimeError("Refusing a keyboard device.")
        return fd
    except BaseException:
        os.close(fd)
        raise


# Match by hardware identifiers. No device-supplied string enters a rule
# unless it first passes the four-hex-digit check in the setup helper.
PORTABLE_RULE = r"""# EdgePad 3 • read-only access to one internal touchpad model
ACTION=="add|change", SUBSYSTEM=="input", KERNEL=="event[0-9]*", \
  ENV{ID_INPUT_TOUCHPAD}=="1", ENV{ID_INPUT_TOUCHPAD_INTEGRATION}=="internal", \
  ENV{ID_INPUT_KEYBOARD}!="1", ENV{ID_INPUT_KEY}!="1", \
  ATTRS{id/bustype}=="@BUS@", ATTRS{id/vendor}=="@VENDOR@", ATTRS{id/product}=="@PRODUCT@", \
  RUN+="/usr/bin/setfacl -m u:@UID@:r-- $env{DEVNAME}"
"""


def access_rule_path():
    legacy = Path(f"/etc/udev/rules.d/99-edgepad-pixa3848-{os.getuid()}.rules")
    if legacy.exists():
        return legacy
    return legacy.with_name(f"99-edgepad-internal-{os.getuid()}.rules")


# Only explicitly requested setup/removal runs this isolated snippet as admin.
# No desktop, reader, or code from the installation directory runs as root.
RULE_ADMIN = r"""
import os, re, subprocess, sys, tempfile
from pathlib import Path
action, event = sys.argv[1:]
uid = int(os.environ['SUDO_UID'])
if uid <= 0 or action not in ('enable', 'remove'):
    sys.exit('Invalid EdgePad setup request.')
if not re.fullmatch(r'event[0-9]+', event) and (action, event) != ('remove', 'offline'):
    sys.exit('Invalid EdgePad setup request.')
legacy = Path(f'/etc/udev/rules.d/99-edgepad-pixa3848-{uid}.rules')
generic = legacy.with_name(f'99-edgepad-internal-{uid}.rules')
model = MODEL_TEMPLATE.replace('@UID@', str(uid))
tokens = ('@BUS@','@VENDOR@','@PRODUCT@')
syspath = Path('/sys/class/input') / event
old_pad = event != 'offline' and (syspath / 'device/name').read_text().strip() == 'PIXA3848:00 093A:3848 Touchpad'
if legacy.exists() and generic.exists():
    sys.exit('Multiple rules present. Review the EdgePad rules before continuing.')
use_legacy = legacy.exists() or (old_pad and not generic.exists())
path = legacy if use_legacy else generic
if path.is_symlink() or (path.exists() and not path.is_file()):
    sys.exit('Refusing a linked or invalid rule.')
if use_legacy:
    rule = RULE_TEMPLATE.replace('@UID@', str(uid))
    if event != 'offline' and not old_pad:
        sys.exit('Touchpad changed. Check the previous access rule.')
elif event == 'offline':
    rule = path.read_text()
    pattern = re.escape(model)
    for token in tokens:
        pattern = pattern.replace(re.escape(token), '[a-f0-9]{4}')
    if not re.fullmatch(pattern, rule):
        sys.exit('Refusing an unfamiliar rule.')
else:
    rule = model
    for token, field in zip(tokens, ('bustype','vendor','product')):
        value = (syspath / 'device/id' / field).read_text().strip()
        if not re.fullmatch('[a-f0-9]{4}', value):
            sys.exit('Invalid touchpad identifier.')
        rule = rule.replace(token, value)
if path.exists() and path.read_text() != rule:
    sys.exit(f'Leaving an unfamiliar file untouched. Check {path}.')
def udev(*args):
    subprocess.run(['/usr/bin/udevadm', *args], check=True, timeout=20)

if event == 'offline':
    path.unlink(missing_ok=True)
    udev('control', '--reload')
    sys.exit(0)

node = '/dev/input/' + event
info = subprocess.check_output(['/usr/bin/udevadm','info','--query=property',str(syspath)], text=True)
flags = set(info.splitlines())
required = {'DEVNAME=' + node,'ID_INPUT_TOUCHPAD=1','ID_INPUT_TOUCHPAD_INTEGRATION=internal'}
if not required <= flags or flags & {'ID_INPUT_KEYBOARD=1','ID_INPUT_KEY=1'}:
    sys.exit('The selected input is not a dedicated internal touchpad.')
def current_permission():
    acl = subprocess.check_output(['/usr/bin/getfacl','-cpn',node], text=True)
    return next((line for line in acl.splitlines() if line.startswith(f'user:{uid}:')), None)

def revoke():
    path.unlink()
    udev('control', '--reload')
    if current_permission() == f'user:{uid}:r--':
        subprocess.run(['/usr/bin/setfacl','-x',f'u:{uid}',node], check=True)

entry = current_permission()
if entry and (not path.exists() or entry != f'user:{uid}:r--'):
    sys.exit('An existing touchpad permission needs review. No changes made.')
if action == 'remove':
    if path.exists():
        revoke()
else:
    created = False
    try:
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', prefix='.edgepad-', suffix='.rules') as f:
                f.write(rule)
                f.flush()
                os.fchmod(f.fileno(), 0o644)
                udev('verify', '--no-summary', f.name)
                os.link(f.name, path)
                created = True
        udev('control', '--reload')
        udev('trigger', '--action=change', '--settle', str(syspath))
        if current_permission() != f'user:{uid}:r--':
            sys.exit('udev did not grant read access to the touchpad.')
    except BaseException:
        if created:
            revoke()
        raise
""".replace("RULE_TEMPLATE", repr(PAD_RULE)).replace("MODEL_TEMPLATE", repr(PORTABLE_RULE))


def change_access(device, enable):
    event = "offline"
    if device is not None:
        node, name, *_ = device
        if not re.fullmatch(r"/dev/input/event[0-9]+", node):
            raise RuntimeError("Invalid touchpad path.")
        if not Path(node).exists():
            raise RuntimeError(f"{node} unavailable. Run setup in your desktop terminal.")
        event = Path(node).name
    elif enable:
        raise RuntimeError("No touchpad detected.")
    if not all(Path("/usr/bin", cmd).is_file() for cmd in ("setfacl","getfacl","udevadm","sudo")):
        raise RuntimeError("Touchpad setup requires sudo, acl and udev.")
    if enable:
        if device != find_pad():
            raise RuntimeError("The selected touchpad changed. Run setup again.")
        print("One-time setup grants your account read-only access to the built-in touchpad.", flush=True)
    result = subprocess.run(["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-S", "-c",
                             RULE_ADMIN, "enable" if enable else "remove", event])
    if result.returncode:
        raise RuntimeError("Could not update touchpad access. See the message above.")


def remove_access():
    if access_rule_path().exists():
        try:
            device = find_pad()
        except RuntimeError:
            device = None
        if device and not Path(device[0]).exists():
            device = None
        change_access(device, False)
        if device:
            print("EdgePad touchpad access removed. Quit any running reader to close its connection.")
        else:
            print("Touchpad rule removed. Restart to clear any existing device permissions.")
    else:
        print("No EdgePad touchpad rule installed.")


def setup_application():
    if desktop_kind() == "other":
        raise RuntimeError("Run setup from GNOME, KDE Plasma or Xfce. Try --demo for a simulated preview.")
    if PACKAGED and APP_ENTRY.exists():
        raise RuntimeError("Remove the old per-user copy first to avoid duplicate launchers.")
    if not PACKAGED and Path("/usr/lib/edgepad/edgepad.py").is_file():
        raise RuntimeError("The system package is installed. Run edgepad --setup instead.")
    device = find_pad()
    if APPDIR.is_symlink():
        raise RuntimeError("Refusing to update a linked EdgePad directory.")
    owned(APP_SCRIPT, "# EdgePad 3 •")
    source = Path(__file__).resolve().read_text()
    compile(source, str(APP_SCRIPT), "exec")
    try:
        os.close(open_pad(device))
    except PermissionError:
        change_access(device, True)
        os.close(open_pad(find_pad()))
    print("Verified touchpad access as your normal user.", flush=True)
    # Keep existing preferences, login choice, GNOME controls and cursor filter.
    if PACKAGED and PREFS.exists() and LOGIN.is_file():
        owned(LOGIN, "X-EdgePad-Owner=edgepad-v3")
        if LOGIN.read_text() != desktop_file(APP_SCRIPT):
            set_login(True)
        if desktop_kind() == "gnome":
            print(set_osd(True))
    elif not PACKAGED and APP_SCRIPT.is_file() and APP_ENTRY.is_file():
        if APP_SCRIPT.read_text() != source:
            write_atomic(APP_SCRIPT, source)
        if desktop_kind() == "gnome" and (EXT/"metadata.json").exists():
            print(set_osd(True))
    else:
        print(install_application())
    subprocess.Popen(["/usr/bin/python3", "-I", str(APP_SCRIPT), "--background"],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    print("EdgePad is ready. If the panel was already open and paused, click Start live.")

class Event(ct.Structure):
    _fields_ = [("sec", ct.c_long), ("usec", ct.c_long), ("kind", ct.c_ushort),
                ("code", ct.c_ushort), ("value", ct.c_int)]


class Sensor:
    """Use the installed libevdev to track slots, including unchanged axes."""
    X, Y, TOOL, TRACK = 0x35, 0x36, 0x37, 0x39
    KEY, ABS = 1, 3
    SYNC, NORMAL = 1, 2

    def __init__(self, fd, w, h):
        self.lib = lib = ct.CDLL("libevdev.so.2")
        self.dev = ct.c_void_p()
        self.fd = fd
        err = lib.libevdev_new_from_fd(fd, ct.byref(self.dev))
        if err < 0:
            raise OSError(-err, os.strerror(-err))
        self.slots = lib.libevdev_get_num_slots(self.dev)
        if self.slots < 2 or not all(self.has(self.ABS, c) for c in (self.X, self.Y, self.TRACK)):
            raise RuntimeError("The selected pad does not report type-B multitouch positions.")
        self.has_tool = self.has(self.ABS, self.TOOL)
        self.reject_keys = [k for k in (0x110, 0x111, 0x112, 0x148, 0x14d, 0x14e, 0x14f)
                            if self.has(self.KEY, k)]
        self.axes = []
        for code, size in [(self.X, w), (self.Y, h)]:
            low = lib.libevdev_get_abs_minimum(self.dev, code)
            high = lib.libevdev_get_abs_maximum(self.dev, code)
            if high <= low:
                raise RuntimeError("Touchpad has an invalid coordinate range.")
            self.axes.append((code, low, size / (high - low)))

    def has(self, kind, code):
        return self.lib.libevdev_has_event_code(self.dev, kind, code)

    def frame(self):
        lib, dev = self.lib, self.dev
        if any(lib.libevdev_get_event_value(dev, self.KEY, k) for k in self.reject_keys):
            return [], True
        touches = []
        get = lib.libevdev_get_slot_value
        for i in range(self.slots):
            tracking = get(dev, i, self.TRACK)
            if tracking < 0:
                continue
            if self.has_tool and get(dev, i, self.TOOL) != 0:
                return [], True
            xy = [(get(dev, i, code) - lo) * scale for code, lo, scale in self.axes]
            touches.append((tracking, *xy))
        return touches, False

    def run(self, swipe):
        ev = Event()
        contacts, unsafe = self.frame()
        if contacts or unsafe:
            swipe.cancel()
        print("READY", flush=True)
        mode = self.NORMAL
        while True:
            ready, _, _ = select.select([self.fd, 0], [], [])
            if 0 in ready:  # Parent closes the command pipe on shutdown.
                return
            while True:
                rc = self.lib.libevdev_next_event(self.dev, mode, ct.byref(ev))
                if rc == -errno.EAGAIN:
                    if mode == self.SYNC:
                        mode = self.NORMAL
                        if self.frame() == ([], False):
                            swipe.lift()
                        continue
                    break
                if rc == -errno.EINTR:
                    continue
                if rc < 0:
                    raise OSError(-rc, os.strerror(-rc))
                if rc == 1:
                    swipe.cancel()
                    mode = self.SYNC
                    continue
                if ev.kind == 0 and ev.code == 0:  # SYN_REPORT
                    action = swipe.feed(*self.frame())
                    if action:
                        print(json.dumps([time.monotonic(), *action]), flush=True)


def reader(fd, w, h, band, tuning=None):
    if os.geteuid() == 0:
        raise RuntimeError("The detector cannot run as root.")
    prefs = Settings(band=band, **(json.loads(tuning) if tuning else {}))
    pad = Sensor(fd, w, h)
    try:
        pad.run(make_swipe(w, h, prefs))
    finally:
        pad.lib.libevdev_free(pad.dev)
        os.close(fd)


def spawn_reader(device, band, prefs=None):
    _, _, w, h, _ = device
    src = str(Path(__file__).resolve())
    opts = [str(w), str(h), str(band)]
    if prefs:
        opts.append(json.dumps({k:getattr(prefs,k) for k in
                                ("left","brightness_step","volume_step","seek_step")}, separators=(",",":")))
    pipes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        fd = open_pad(device)
    except PermissionError:
        command = "edgepad" if PACKAGED else f'python3 -I "{src}"'
        raise RuntimeError(f"Touchpad access is off. Run {command} --setup once in Terminal.") from None
    try:
        return subprocess.Popen(["/usr/bin/python3", "-I", src, "--read-fd", str(fd),
                                 *opts], pass_fds=(fd,), **pipes)
    finally:
        os.close(fd)

PROPS = "org.freedesktop.DBus.Properties"
DISPLAY = "org.gnome.Mutter.DisplayConfig"
DISPLAY_PATH = "/org/gnome/Mutter/DisplayConfig"
MPRIS = "org.mpris.MediaPlayer2."
PLAYER = MPRIS + "Player"
MEDIA_PATH = "/org/mpris/MediaPlayer2"
SAVER = "org.gnome.ScreenSaver"


def choose_player(players, require_seek=True):
    """Use a single playing session, or a single paused session if all are paused."""
    for status in ("Playing", "Paused"):
        pool = [(key, p) for key, p in players.items() if p.get("PlaybackStatus") == status]
        if len(pool) > 1:
            raise RuntimeError(f"Multiple {status.lower()} players. Use --player with a unique name.")
        if pool:
            name, p = pool[0]
            if not p.get("CanControl", True) or (require_seek and not p.get("CanSeek")):
                raise RuntimeError(f"{name[len(MPRIS):]} does not offer seeking for this media.")
            return name, p.get("Metadata", {}).get("mpris:trackid")
    raise RuntimeError("No playing or paused player found. Start a video and run --check.")


def adjust_volume(delta):
    tick = f"{abs(delta)}%{'+' if delta > 0 else '-'}"
    cmd = [WPCTL, "set-volume", "--limit", "1.0", SINK, tick]
    result = subprocess.run(cmd, capture_output=True, timeout=1)
    if result.returncode:
        raise RuntimeError("Volume change failed. Check wpctl status and the default output.")


LOGIND = "org.freedesktop.login1"
SESSION = LOGIND + ".Session"
SESSION_PATH = "/org/freedesktop/login1/session/auto"
BACKLIGHT = Path("/sys/class/backlight")
WMCTRL = "/usr/bin/wmctrl"
KWIN = "org.kde.KWin"
KDESKTOPS = KWIN + ".VirtualDesktopManager"
KBRIGHT = "org.kde.ScreenBrightness"
KBRIGHT_PATH = "/org/kde/ScreenBrightness"
KOSD = "org.kde.osdService"


def desktop_kind():
    names = set(os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":"))
    if "GNOME" in names:
        return "gnome"
    if "KDE" in names:
        return "kde"
    if "XFCE" in names or "XFCE4" in names:
        return "xfce"
    return "other"


def x11_workspace(delta):
    if desktop_kind() != "xfce" or os.environ.get("XDG_SESSION_TYPE") != "x11":
        raise RuntimeError("Workspace switching needs KDE Plasma, Xfce on X11 or EdgePad Controls on GNOME.")
    result = subprocess.run([WMCTRL, "-d"], text=True, capture_output=True, timeout=1)
    rows = [s.split()[:2] for s in result.stdout.splitlines()]
    rows = [(int(i), mark) for i, mark in rows if i.isdecimal()] if all(len(s)==2 for s in rows) else []
    active = [i for i, mark in rows if mark == "*"]
    if result.returncode or len(active) != 1:
        raise RuntimeError("Could not identify the active Xfce workspace.")
    target = active[0] + (1 if delta > 0 else -1)
    if target not in {i for i, _ in rows}:
        return active[0] + 1
    result = subprocess.run([WMCTRL, "-s", str(target)], capture_output=True, timeout=1)
    if result.returncode:
        raise RuntimeError("Xfce could not switch workspaces.")
    return target + 1


def system_panel():
    candidates = sorted(BACKLIGHT.glob("*"))
    if len(candidates) != 1:
        raise RuntimeError("Need exactly one laptop backlight for automatic adjustment.")
    path = candidates[0]
    try:
        value = int((path/"brightness").read_text())
        maximum = int((path/"max_brightness").read_text())
    except (OSError, ValueError) as exc:
        raise RuntimeError("Cannot read the built-in backlight.") from exc
    if not 0 <= value <= maximum or maximum < 1:
        raise RuntimeError("Invalid backlight range.")
    return None, dict(connector=path.name, value=value, min=0, max=maximum)


class Desktop:
    def __init__(self, player_filter=None):
        from gi.repository import Gio, GLib
        self.gio, self.glib = Gio, GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.player_filter = player_filter
        self.gesture_id = None
        self.target = None

    def call(self, name, path, iface, method, sig="()", args=()):
        try:
            bus = self.bus
            if name == LOGIND:
                bus = self.gio.bus_get_sync(self.gio.BusType.SYSTEM, None)
            result = bus.call_sync(
                name, path, iface, method, self.glib.Variant(sig, args), None,
                self.gio.DBusCallFlags.NO_AUTO_START, 700, None)
        except self.glib.Error as e:
            raise RuntimeError(f"{name} / {method} unavailable. {e.message}") from None
        unpacked = result.unpack()
        return unpacked[0] if unpacked else None

    def locked(self):
        if desktop_kind() == "gnome":
            for name in ("org.gnome.Shell.ScreenShield", SAVER):
                try:
                    return self.call(name, "/org/gnome/ScreenSaver", SAVER, "GetActive") is not False
                except RuntimeError:
                    continue
            raise RuntimeError("Cannot verify the GNOME lock state.")
        state = self.call(LOGIND, SESSION_PATH, PROPS, "GetAll", "(s)", (SESSION,))
        if (state.get("Active") is not True or state.get("LockedHint") is not False
                or state.get("Remote") is not False or state.get("Type") not in ("x11","wayland")):
            return True
        # Also respect a desktop screensaver that has not updated logind yet.
        for name,path in (("org.xfce.ScreenSaver", "/org/xfce/ScreenSaver"),
                          ("org.freedesktop.ScreenSaver", "/ScreenSaver")):
            try:
                return self.call(name, path, name, "GetActive") is not False
            except RuntimeError:
                continue
        return False

    def panel(self):
        if desktop_kind() == "gnome":
            try:
                return self.mutter_panel()
            except RuntimeError:
                pass
        if desktop_kind() == "kde":
            try:
                return self.kde_panel()
            except RuntimeError:
                pass
        return system_panel()

    def get(self, name, path, iface, prop):
        return self.call(name, path, PROPS, "Get", "(ss)", (iface, prop))

    def kde_panel(self):
        """Ask PowerDevil, so Plasma's own slider stays in step."""
        for display in self.get(KBRIGHT, KBRIGHT_PATH, KBRIGHT, "DisplaysDBusNames"):
            path = f"{KBRIGHT_PATH}/{display}"
            p = self.call(KBRIGHT, path, PROPS, "GetAll", "(s)", (KBRIGHT+".Display",))
            if p.get("IsInternal") and p.get("MaxBrightness", 0) > 0 and "Brightness" in p:
                return "kde", dict(connector=display, path=path, value=p["Brightness"],
                                   min=0, max=p["MaxBrightness"])
        raise RuntimeError("Plasma does not report an adjustable laptop panel.")

    def kde_workspace(self, delta):
        path = "/VirtualDesktopManager"
        # Each row is (position, id, name).
        ids = [row[1] for row in sorted(self.get(KWIN, path, KDESKTOPS, "desktops"))]
        current = self.get(KWIN, path, KDESKTOPS, "current")
        if current not in ids:
            raise RuntimeError("Could not identify the active virtual desktop.")
        index = ids.index(current)
        target = max(0, min(len(ids)-1, index + (1 if delta > 0 else -1)))
        if target != index:
            self.call(KWIN, path, PROPS, "Set", "(ssv)",
                      (KDESKTOPS, "current", self.glib.Variant("s", ids[target])))
        return target + 1

    def mutter_panel(self):
        serial, panels = self.call(DISPLAY, DISPLAY_PATH, PROPS, "Get",
                                   "(ss)", (DISPLAY, "Backlight"))
        for p in panels:
            if (p.get("connector", "").startswith(("eDP", "LVDS", "DSI"))
                    and p.get("active", True) and "value" in p
                    and p.get("max", 0) > p.get("min", 0)):
                return serial, p
        raise RuntimeError("GNOME does not report an adjustable active laptop panel.")

    def brightness(self, delta):
        serial, p = self.panel()
        low, high = p.get("min", 0), p["max"]
        scale = high - low
        # Preserve very low settings on a downward swipe, never darken below 5%.
        floor = min(p["value"], low + math.ceil(scale * .05))
        step = max(1, round(scale * abs(delta) / 100))
        target = max(floor, min(high, p["value"] + (step if delta > 0 else -step)))
        if target != p["value"] and serial is None:
            self.call(LOGIND, SESSION_PATH, SESSION, "SetBrightness",
                      "(ssu)", ("backlight", p["connector"], target))
        elif target != p["value"] and serial == "kde":
            # 1 suppresses Plasma's popup. show() displays it if feedback is on.
            self.call(KBRIGHT, p["path"], KBRIGHT+".Display", "SetBrightness", "(iu)", (target, 1))
        elif target != p["value"]:
            self.call(DISPLAY, DISPLAY_PATH, DISPLAY, "SetBacklight",
                      "(usi)", (serial, p["connector"], target))

        return "brightness", round((target - low) / scale * 100)

    def properties(self, name):
        return self.call(name, MEDIA_PATH, PROPS, "GetAll", "(s)", (PLAYER,))

    def sessions(self):
        names = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                          "org.freedesktop.DBus", "ListNames")
        players, error = {}, None
        for name in sorted(n for n in names if n.startswith(MPRIS)):
            short = name[len(MPRIS):]
            if self.player_filter:
                if not short.casefold().startswith(self.player_filter.casefold()):
                    continue
            elif short == "playerctld":
                continue  # Mirrors another player, so it would look like a second one.
            try:
                players[name] = self.properties(name)
            except RuntimeError as exc:
                error = exc  # One unresponsive player must not block the others.
        if error and not players:
            raise error
        # Plasma Browser Integration repeats the browser's own player and names its process.
        proxies = {name: p["Metadata"]["kde:pid"] for name, p in players.items()
                   if p.get("Metadata", {}).get("kde:pid")}
        for name in [n for n in players if n not in proxies] if proxies else ():
            try:
                pid = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                "GetConnectionUnixProcessID", "(s)", (name,))
            except RuntimeError:
                continue
            if pid in proxies.values():
                del players[name]
        return players

    def media_target(self, gesture_id, seek):
        if self.gesture_id != gesture_id:
            self.gesture_id = gesture_id
            self.target = None
            players = self.sessions()
            self.target = choose_player(players, require_seek=seek)
            p = players[self.target[0]]
        elif self.target is None:
            raise RuntimeError("Lift your finger to select a player again.")
        else:
            p = self.properties(self.target[0])
        name, track = self.target
        if (track != p.get("Metadata", {}).get("mpris:trackid")
                or (seek and not p.get("CanSeek")) or not p.get("CanControl", True)
                or p.get("PlaybackStatus") == "Stopped"):
            self.target = None
            raise RuntimeError("Media changed. Lift your finger and try again.")
        return name, p

    def media(self, gesture_id, edge, delta):
        name, p = self.media_target(gesture_id, edge == "seek")
        if edge == "seek":
            usec = delta * 1_000_000
            duration = p.get("Metadata", {}).get("mpris:length", 0)
            pos = p.get("Position")
            if usec > 0 and duration > 0 and pos is not None:
                usec = min(usec, max(0, duration - pos - 500_000))
            if usec:
                self.call(name, MEDIA_PATH, PLAYER, "Seek", "(x)", (usec,))
            return "seek", round(usec / 1_000_000)
        if edge == "speed":
            lo = max(0.5, p.get("MinimumRate", 1.0))
            hi = min(2.0, p.get("MaximumRate", 1.0))
            if hi <= lo or "Rate" not in p:
                raise RuntimeError("This player does not offer speed control. Try Play / pause.")
            rate = min(hi, max(lo, p["Rate"] + delta / 100))
            self.call(name, MEDIA_PATH, PROPS, "Set", "(ssv)",
                      (PLAYER, "Rate", self.glib.Variant("d", rate)))
            return "speed", round(rate * 100)
        if edge == "playback":
            method, cap = ("Play", "CanPlay") if delta > 0 else ("Pause", "CanPause")
        else:
            method, cap = ("Next", "CanGoNext") if delta > 0 else ("Previous", "CanGoPrevious")
        if not p.get(cap):
            raise RuntimeError(f"{method} is unavailable for this media.")
        self.call(name, MEDIA_PATH, PLAYER, method)
        return method.lower(), 0

    def apply(self, gesture_id, edge, delta):
        if self.locked():
            raise RuntimeError("Session is locked.")
        if edge == "workspace":
            if desktop_kind() == "kde":
                return "workspace", self.kde_workspace(delta)
            if desktop_kind() != "gnome":
                return "workspace", x11_workspace(delta)
            try:
                index = self.bridge("Move", "(i)", (1 if delta > 0 else -1,))
            except RuntimeError:
                raise RuntimeError("Workspaces need EdgePad Controls. Enable it and sign in again.") from None
            if not index:
                raise RuntimeError("Workspace switching is unavailable right now.")
            return "workspace", index
        if edge == "brightness":
            return self.brightness(delta)
        if edge == "volume":
            adjust_volume(delta)
            return "volume", None
        if edge in ("seek", "speed", "playback", "tracks"):
            return self.media(gesture_id, edge, delta)
        raise RuntimeError("Unrecognised action.")

    def bridge(self, method, signature="()", args=()):
        return self.call("org.gnome.Shell", BUS_PATH, BUS_IFACE, method, signature, args)

    def connected(self):
        if desktop_kind() != "gnome":
            return False
        try:
            return self.bridge("Version") == 3
        except RuntimeError:
            return False

    def show(self, kind, value):
        """Send feedback. A failure here must never trigger a second media action."""
        if kind == "workspace":
            return  # The desktop displays workspace transitions.
        if kind == "volume":
            result = subprocess.run([WPCTL, "get-volume", SINK], capture_output=True,
                                    text=True, timeout=.5, env={**os.environ, "LC_ALL":"C"})
            if result.returncode or not result.stdout.startswith("Volume:"):
                return
            value = round(float(result.stdout.split()[1]) * 100)
            if "[MUTED]" in result.stdout:
                kind = "muted"
        if desktop_kind() == "gnome" and (EXT/"extension.js").is_file() and time.monotonic() >= getattr(self, "retry_osd", 0):
            try:
                self.bridge("Show", "(si)", (kind, value))
                return
            except RuntimeError:
                self.retry_osd = time.monotonic() + 2
        msg = feedback_label(kind, value)
        if desktop_kind() == "kde":
            method, sig, args = "showText", "(ss)", (ICONS[kind], msg)
            if kind in ("volume", "muted", "brightness"):
                method = "brightnessChanged" if kind == "brightness" else "volumeChanged"
                sig, args = "(i)", (0 if kind == "muted" else value,)
            try:
                self.call("org.kde.plasmashell", "/org/kde/osdService", KOSD, method, sig, args)
                return
            except RuntimeError:
                pass  # Fall back to a notification.
        hints = {"transient": self.glib.Variant("b", True),
                 "suppress-sound": self.glib.Variant("b", True)}
        if kind in ("volume","brightness"):
            hints["value"] = self.glib.Variant("i", max(0, min(100, value)))
        self.notice = self.call("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                                "org.freedesktop.Notifications", "Notify", "(susssasa{sv}i)",
                                ("EdgePad", getattr(self, "notice", 0), ICONS[kind], msg,
                                 "", [], hints, 1100))


ICONS = {"brightness":"display-brightness-symbolic", "volume":"audio-volume-high-symbolic",
         "muted":"audio-volume-muted-symbolic", "seek":"media-seek-forward-symbolic",
         "speed":"preferences-system-time-symbolic", "play":"media-playback-start-symbolic",
         "pause":"media-playback-pause-symbolic", "next":"media-skip-forward-symbolic",
         "previous":"media-skip-backward-symbolic"}


def feedback_label(kind, value):
    if kind == "workspace":
        return f"Workspace {value}"
    if kind == "speed":
        return f"Speed   {value/100:g}×"
    if kind == "seek":
        return f"Seek   {value:+d} s"
    if kind in ("brightness", "volume", "muted"):
        return f"{kind.title()}   {value}%"
    return kind.title()

def check(desktop):
    print("Read-only checks • start a video first to see whether it supports seeking.")
    try:
        _, p = desktop.panel()
        print(f"Display     {p['connector']}   backlight available")
    except RuntimeError as e:
        print("Display    ", e)
    try:
        result = subprocess.run([WPCTL, "get-volume", SINK], capture_output=True,
                                text=True, timeout=2)
        print("Audio      ", result.stdout.strip() or "No default output found")
    except (OSError, subprocess.TimeoutExpired) as e:
        print("Audio      ", e)
    try:
        print("Screen     ", "Locked" if desktop.locked() else "Unlocked")
    except RuntimeError as e:
        print("Screen     ", e)
    try:
        players = desktop.sessions()
        for name, props in players.items():
            can_seek = "yes" if props.get("CanSeek") else "no"
            print(f"Player      {name[len(MPRIS):]}   {props.get('PlaybackStatus')}   seek={can_seek}")
        print("Selected   ", choose_player(players)[0][len(MPRIS):])
    except RuntimeError as e:
        print("Media      ", e)


FILTER_CODE = r"""-- EdgePad 2 • PIXA3848 only • generated input filter
-- libinput plugin v1. Reads no files and does not change the kernel device.
-- It only affects this compositor. The independent read-only detector still
-- receives original touch positions. Disable with --remove-filter and log in again.
libinput:register({1})
local band, left = @BAND@, @LEFT@
local E = evdev
local X, Y, ID, SLOT = E.ABS_MT_POSITION_X, E.ABS_MT_POSITION_Y, E.ABS_MT_TRACKING_ID, E.ABS_MT_SLOT
local function item(u,v) return {usage=u, value=v} end

libinput:connect("new-evdev-device", function(dev)
    local hw, props, axes = dev:info(), dev:udev_properties(), dev:absinfos()
    if hw.vid ~= 0x093a or hw.pid ~= 0x3848 or hw.bustype ~= E.BUS_I2C
        or dev:name() ~= "PIXA3848:00 093A:3848 Touchpad"
        or not props.ID_INPUT_TOUCHPAD or not axes[SLOT] or not axes[X] or not axes[Y] then return end
    local function mm(v,a,span) return span*(v-a.minimum)/(a.maximum-a.minimum) end
    if axes[X].maximum <= axes[X].minimum or axes[Y].maximum <= axes[Y].minimum then return end
    local slot, exposed, slots, pending, buttons = 0, 0, {}, nil, {}
    local restore={}
    local function edge(x,y)
        if x>band and x<121-band then
            if y<=band then return "top",6 end
            if y>=73-band then return "bottom",9 end
        elseif y>band and y<73-band then
            if x>=121-band then return "right",5 end
            if left and x<=band then return "left",@PITCH@ end
        end
    end
    -- Release a resting contact even if the pad sends no more movement.
    libinput:connect("timer-expired", function(now)
        if pending and not pending.claimed then
            dev:prepend_frame(pending.frame)
            exposed=pending.k
            pending=nil
        end
    end)
    dev:connect("device-removed", function()
        libinput:timer_cancel()
        libinput:connect("timer-expired", function() end)
        pending=nil
        slots={}
    end)
    dev:connect("evdev-frame", function(device,frame,now)
        local startslot, down, unsafe = slot, false, false
        local press = next(buttons) ~= nil
        for _,event in ipairs(frame) do
            local u,v = event.usage,event.value
            if u==SLOT then slot=v end
            local s = slots[slot] or {}
            slots[slot] = s
            if u==ID then
                if v>=0 then down=true s.id=v else s.id=nil end
            elseif u==X then s.x=v
            elseif u==Y then s.y=v
            elseif u==E.ABS_MT_TOOL_TYPE then s.tool=v
            elseif u==E.BTN_LEFT or u==E.BTN_RIGHT or u==E.BTN_MIDDLE then
                if v>0 then buttons[u]=true else buttons[u]=nil end
                press=true
            elseif v>0 and (u==E.BTN_TOOL_DOUBLETAP or u==E.BTN_TOOL_TRIPLETAP
                or u==E.BTN_TOOL_QUADTAP or u==E.BTN_TOOL_QUINTTAP) then unsafe=true end
        end
        local count,k,s=0,nil,nil
        for index,state in pairs(slots) do
            if state.id then count=count+1 k=index s=state end
        end
        local valid=count==1 and s.x and s.y and (s.tool or 0)==0 and not unsafe and not press
        local x,y
        if valid then x=mm(s.x,axes[X],121) y=mm(s.y,axes[Y],73) end
        -- Realign the selected slot if a previous swipe hid a slot change.
        local function forward()
            local mustselect=startslot~=exposed
            exposed=slot
            if mustselect then table.insert(frame,1,item(SLOT,startslot)) end
            if down and next(restore) then
                for index,state in pairs(slots) do
                    if state.id and restore[index] and state.x and state.y then
                        frame[#frame+1]=item(SLOT,index)
                        frame[#frame+1]=item(X,state.x)
                        frame[#frame+1]=item(Y,state.y)
                        frame[#frame+1]=item(SLOT,slot)
                        restore[index]=nil
                        mustselect=true
                    end
                end
            end
            if mustselect then return frame end
        end
        if not pending then
            if not down or not valid then return forward() end
            local side,pitch=edge(x,y)
            if not side then return forward() end
            local first={item(SLOT,startslot)}
            for _,ev in ipairs(frame) do first[#first+1]=item(ev.usage,ev.value) end
            -- The kernel can omit axes identical to the last contact.
            first[#first+1]=item(SLOT,k)
            first[#first+1]=item(X,s.x)
            first[#first+1]=item(Y,s.y)
            libinput:timer_set_relative(180000)
            pending={frame=first,k=k,id=s.id,x=x,y=y,side=side,pitch=pitch,when=now}
            return {}
        end
        local p=pending
        if valid and p.k==k and p.id==s.id and not down then
            if p.claimed then return {} end
            local vertical=p.side=="right" or p.side=="left"
            local dx,dy=math.abs(x-p.x),math.abs(y-p.y)
            local drift=vertical and dx or dy
            local travel=vertical and dy or dx
            local depth=({top=y,bottom=73-y,right=121-x,left=x})[p.side]
            if depth<=band+2 and not (drift>4 and drift*2>travel) and now-p.when<=180000 then
                if travel>=math.max(p.pitch,drift*2) then p.claimed=true libinput:timer_cancel() end
                return {}
            end
        end
        pending=nil
        libinput:timer_cancel()
        if p.claimed and count==0 and not press then
            restore[p.k]=true
            return {}
        end
        -- Hand a tap, inward motion, click or second contact back to GNOME.
        -- Rebase the hidden finger for transitions to a multi-finger gesture.
        local tracked=slots[p.k]
        if tracked and tracked.id==p.id and (p.claimed or count>1 or press) then
            p.frame[#p.frame-1].value=tracked.x
            p.frame[#p.frame].value=tracked.y
        end
        restore[p.k]=nil
        device:prepend_frame(p.frame)
        exposed=p.k
        return forward()
    end)
end)
"""
INDICATOR = r"""// EdgePad 3 • GNOME 51 controls
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Volume from 'resource:///org/gnome/shell/ui/status/volume.js';

const schema = '<node><interface name="io.github.EdgePad.Controls">' +
    '<method name="Version"><arg type="u" direction="out"/></method>' +
    '<method name="Move"><arg type="i" direction="in"/><arg type="i" direction="out"/></method>' +
    '<method name="Show"><arg type="s" direction="in"/><arg type="i" direction="in"/></method>' +
    '</interface></node>';
const media = new Map([
    ['play', 'media-playback-start-symbolic'], ['pause', 'media-playback-pause-symbolic'],
    ['speed', 'preferences-system-time-symbolic'], ['next', 'media-skip-forward-symbolic'],
    ['previous', 'media-skip-backward-symbolic'], ['seek', 'media-seek-forward-symbolic'],
]);

function dial(icon, label, level = null, max = 1) {
    const manager = Main.osdWindowManager;
    const symbol = Gio.Icon.new_for_string(icon);
    if (typeof manager.showAll === 'function')
        manager.showAll(symbol, label, level, max);
    else
        manager.show(-1, symbol, label, level, max);
}

export default class EdgePadControls extends Extension {
    enable() {
        this._sound = new Gio.Settings({schema_id: 'org.gnome.desktop.sound'});
        this._obj = Gio.DBusExportedObject.wrapJSObject(schema, this);
        this._obj.export(Gio.DBus.session, '/io/github/EdgePad/Controls');
    }

    disable() {
        this._obj?.unexport();
        this._obj = null;
        this._sound = null;
    }

    Version() {
        return 3;
    }

    Move(step) {
        if (Main.sessionMode.isLocked || !Main.sessionMode.hasWorkspaces ||
            Math.abs(step) !== 1 || Main.modalCount > 0)
            return 0;
        const wm = global.workspace_manager;
        const current = wm.get_active_workspace_index();
        const next = Math.max(0, Math.min(wm.n_workspaces - 1, current + step));
        if (next !== current)
            Main.wm.actionMoveWorkspace(wm.get_workspace_by_index(next));
        return next + 1;
    }

    Show(kind, value) {
        if (Main.sessionMode.isLocked || Math.abs(value) > 10000)
            return;
        const level = Math.min(1, Math.max(0, value / 100));
        if (kind === 'brightness') {
            dial('display-brightness-symbolic', null, level);
        } else if (kind === 'volume' || kind === 'muted') {
            const muted = kind === 'muted' || value === 0;
            const icon = muted ? 'muted' : level <= 1/3 ? 'low' : level <= 2/3 ? 'medium' : 'high';
            let max = 1;
            let label = 'Speaker';
            try {
                const mixer = Volume.getMixerControl();
                const output = mixer.get_default_sink();
                if (output && output.get_ports().length && /headphone|headset|earbud/i.test(output.get_port()?.port ?? ''))
                    label = 'Headphones';
                if (this._sound.get_boolean('allow-volume-above-100-percent')) {
                    const ratio = mixer.get_vol_max_amplified() / mixer.get_vol_max_norm();
                    if (Number.isFinite(ratio) && ratio >= 1)
                        max = ratio;
                }
            } catch {
                // Audio may be reconnecting. The measured level is still available.
            }
            dial('audio-volume-' + icon + '-symbolic', label, muted ? 0 : level, max);
        } else if (media.has(kind)) {
            let name = media.get(kind);
            let label = kind.charAt(0).toUpperCase() + kind.slice(1);
            if (kind === 'seek') {
                label = (value > 0 ? '+' : '') + value + ' s';
                if (value < 0)
                    name = 'media-seek-backward-symbolic';
            } else if (kind === 'speed') {
                label = (value / 100) + '×';
            }
            dial(name, label);
        }
    }
}
"""
MANIFEST = json.dumps({"uuid":UUID, "name":"EdgePad Controls",
                       "description":"Native brightness and volume dials and one-step workspace switching.",
                       "shell-version":[str(v) for v in range(46,52)], "version":3, "edgepad-owner":"edgepad-v3"}, indent=2)+"\n"


def owned(path, marker):
    if path.is_symlink() or (path.exists() and
            (not path.is_file() or marker not in path.read_text())):
        raise RuntimeError(f"Leaving an unfamiliar file untouched. Check {path}.")


def manage(path, marker, data, enable):
    owned(path,marker)
    if enable:
        write_atomic(path,data)
    else:
        path.unlink(missing_ok=True)


def filter_code(prefs):
    return FILTER_CODE.replace("@BAND@", str(prefs.band)).replace(
        "@LEFT@", "false" if prefs.left == "off" else "true").replace("@PITCH@", "14" if prefs.left == "workspace" else "12")


def set_filter(enable, prefs):
    if enable:
        _, name, w, h, _ = find_pad()
        if (name,w,h) != ("PIXA3848:00 093A:3848 Touchpad",121,73):
            raise RuntimeError("This filter is only for the 121 × 73 mm PIXA3848.")
    manage(FILTER, "-- EdgePad 2 • PIXA3848 only", filter_code(prefs), enable)
    return ("Cursor filter saved." if enable else "Cursor filter removed.") + " Sign out and back in to apply."


def set_shell_enabled(enable):
    """Queue only our UUID. A new local extension is discovered at sign-in."""
    from gi.repository import Gio
    schemas = Gio.SettingsSchemaSource.get_default()
    if not schemas or not schemas.lookup("org.gnome.shell", True):
        if enable:
            raise RuntimeError("GNOME Shell is unavailable.")
        return ""
    shell = Gio.Settings.new("org.gnome.shell")
    keys = ("enabled-extensions", "disabled-extensions")
    original = {key:list(shell.get_strv(key)) for key in keys}
    wanted = {key:[name for name in original[key] if name != UUID] for key in keys}
    if enable:
        wanted[keys[0]].append(UUID)
    if any(wanted[k] != original[k] and not shell.is_writable(k) for k in keys):
        raise RuntimeError("GNOME extension settings are locked by your administrator.")
    shell.delay()
    for k in keys:
        if original[k] != wanted[k] and not shell.set_strv(k, wanted[k]):
            shell.revert()
            raise RuntimeError("GNOME could not save the EdgePad extension setting.")
    shell.apply()
    Gio.Settings.sync()
    if any((UUID in shell.get_strv(k)) != (UUID in wanted[k]) for k in keys):
        raise RuntimeError("Could not verify GNOME extension settings. Run from your desktop terminal.")
    if enable and shell.get_boolean("disable-user-extensions"):
        return "User extensions are off. Turn them on in GNOME Extensions, then sign in again."
    return ""


def set_osd(enable):
    if enable and desktop_kind() != "gnome":
        raise RuntimeError("GNOME controls are only available in a GNOME session.")
    meta, js = EXT/"metadata.json", EXT/"extension.js"
    if EXT.is_symlink():
        raise RuntimeError("Refusing to edit a linked extension directory.")
    owned(meta, '"edgepad-owner": "edgepad-v3"')
    owned(js, "// EdgePad 3 • GNOME 51 controls")
    if enable:
        write_atomic(js, INDICATOR)
        write_atomic(meta, MANIFEST)
        return set_shell_enabled(True) or "GNOME controls enabled. Sign out and back in to load them."
    set_shell_enabled(False)
    js.unlink(missing_ok=True)
    meta.unlink(missing_ok=True)
    if EXT.exists() and not any(EXT.iterdir()):
        EXT.rmdir()
    return "Removed GNOME controls. Sign out and back in to complete removal."


ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<!-- EdgePad 3 icon -->
<defs><linearGradient id="pad" x2="0" y2="1">
<stop stop-color="#35445d"/><stop offset="1" stop-color="#131e30"/></linearGradient></defs>
<rect x="5" y="18" width="118" height="96" rx="20" fill="#101621"/>
<rect x="5" y="14" width="118" height="96" rx="20" fill="url(#pad)" stroke="#637285" stroke-width="2"/>
<g fill="none" stroke-linecap="round" stroke-width="8">
<path d="M33 28H95" stroke="#ffc76d"/><path d="M33 96H95" stroke="#80b8ff"/>
<path d="M19 42V82" stroke="#c6a3ff"/><path d="M109 42V82" stroke="#6eeac0"/>
</g><path d="M48 80L52 42 83 65 66 65 73 80 65 84 58 69Z" fill="white"/></svg>
"""


# Desktops recolour a symbolic icon to suit a light or dark panel.
TRAY_ICON = "edgepad-tray-symbolic"
TRAY_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="122 143 1010 1010">
<style id="current-color-scheme" type="text/css">.ColorScheme-Text { color:#232629; }</style>
<path class="ColorScheme-Text" fill="currentColor" fill-rule="evenodd" d="M610 373L560 343Q545 335 530 343L301 469 145 793 265 673 542 607H610ZM652 373L700 343Q715 335
730 343L955 469 1110 796 990 677 716 607H652ZM155 834L277 711 542 650H708L977 711 1098 834 967
957Q963 960 957 960H296Q290 960 286 957ZM405 772Q377 775 377 804L390 835Q400 857 420 857H833Q855
857 865 832L877 804Q877 775 849 772Z"/></svg>
"""
SNI = "org.kde.StatusNotifierItem"
SNI_WATCHER = "org.kde.StatusNotifierWatcher"
SNI_XML = f"""<node><interface name="{SNI}">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconThemePath" type="s" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
</interface></node>"""


class Tray:
    """A tray icon that exists only between show() and hide().

    Without a tray, such as plain GNOME, nothing appears and nothing fails.
    """
    def __init__(self, clicked):
        from gi.repository import Gio, GLib
        self.gio, self.clicked = Gio, clicked
        self.token = ""
        self.owner = self.watch = self.count = 0
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        self.icons = runtime/"edgepad-icons"
        text = GLib.Variant
        self.props = {"Category":text("s","Hardware"), "Id":text("s","edgepad"), "Title":text("s","EdgePad"),
                      "Status":text("s","Active"), "IconName":text("s",TRAY_ICON),
                      "IconThemePath":text("s",str(self.icons)), "ItemIsMenu":text("b",False),
                      "ToolTip":text("(sa(iiay)ss)",(TRAY_ICON,[],"EdgePad","Gestures are on. Click for settings."))}
        self.args = lambda name: text("(s)",(name,))
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.bus.register_object("/StatusNotifierItem", Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0],
                                 self.method, lambda *a: self.props[a[4]], None)

    def method(self, _bus, _sender, _path, _iface, name, args, call):
        call.return_value(None)
        if name == "ProvideXdgActivationToken":
            self.token = args.unpack()[0]
        elif name != "Scroll":
            token, self.token = self.token, ""
            self.clicked(token)

    def show(self):
        if self.owner:
            return
        write_atomic(self.icons/(TRAY_ICON+".svg"), TRAY_SVG)
        self.count += 1
        name = f"{SNI}-{os.getpid()}-{self.count}"
        def register(*_):
            self.bus.call(SNI_WATCHER, "/StatusNotifierWatcher", SNI_WATCHER, "RegisterStatusNotifierItem",
                          self.args(name), None, self.gio.DBusCallFlags.NO_AUTO_START, 2000, None, None)
        def acquired(*_):
            # Also runs again if the desktop panel restarts.
            if self.owner and not self.watch:
                self.watch = self.gio.bus_watch_name_on_connection(self.bus, SNI_WATCHER, 0, register, None)
        self.owner = self.gio.bus_own_name_on_connection(self.bus, name, 0, acquired, None)

    def hide(self):
        # Giving up the name removes the icon.
        if self.watch:
            self.gio.bus_unwatch_name(self.watch)
        if self.owner:
            self.gio.bus_unown_name(self.owner)
        self.owner = self.watch = 0


def desktop_file(script, background=True):
    path = str(script)
    if any(c in path for c in '\n\r\t'):
        raise ValueError("Unsupported control character in file path.")
    escaped = path.replace("%","%%")
    for ch in ('\\','"','`','$'):
        escaped = escaped.replace(ch,'\\'+ch)
    escaped = escaped.replace('\\','\\\\')
    options = "--background" if background else "--gui"
    return ('[Desktop Entry]\nType=Application\nName=EdgePad\n'
            f'Icon={APP_ID}\nComment=Adjust touchpad edge controls\n'
            f'Exec=/usr/bin/python3 -I "{escaped}" {options}\n'
            'OnlyShowIn=GNOME;KDE;XFCE;\nTerminal=false\nCategories=Settings;HardwareSettings;\n'
            'Keywords=touchpad;swipe;brightness;volume;workspace;\n'
            'X-EdgePad-Owner=edgepad-v3\n')


def set_login(enable):
    if enable and not APP_SCRIPT.exists():
        raise RuntimeError("Install EdgePad first so the login entry has a permanent location.")
    manage(LOGIN, "X-EdgePad-Owner=edgepad-v3", desktop_file(APP_SCRIPT), enable)
    if enable:
        return "EdgePad will run in the background at sign-in."
    return "Start at login is off."


def initial_settings():
    if PREFS.is_file():
        return load_prefs()
    if V2_SETTINGS.is_file():
        try:
            v2 = Settings(**json.loads(V2_SETTINGS.read_text()))
        except (ValueError,TypeError) as exc:
            raise RuntimeError(f"Cannot import previous settings. {exc}") from None
        return replace(v2,band=10 if v2.band==7 else v2.band,
                       left="workspace" if v2.left=="off" else v2.left)
    return Settings()


def install_application(enable=True):
    """Install under XDG user paths. Preserve v2 code and settings for rollback."""
    items = {
        APP_SCRIPT:"# EdgePad 3 •", APP_ICON:"<!-- EdgePad 3 icon -->",
        APP_ENTRY:"X-EdgePad-Owner=edgepad-v3", LOGIN:"X-EdgePad-Owner=edgepad-v3",
        EXT/"metadata.json":'"edgepad-owner": "edgepad-v3"',
        EXT/"extension.js":"// EdgePad 3 • GNOME 51 controls",
        SAVED_LOGIN:"X-EdgePad-Owner=edgepad-v2",
    }
    local_files = () if PACKAGED else (APP_SCRIPT, APP_ENTRY, APP_ICON)
    if PACKAGED:
        for f in (APP_SCRIPT, APP_ENTRY, APP_ICON):
            del items[f]
        if enable and APP_ENTRY.exists():
            raise RuntimeError("A user-installed copy takes precedence. Remove it before package setup.")
    if APPDIR.is_symlink() or EXT.is_symlink() or PREFS.is_symlink():
        raise RuntimeError("A linked EdgePad destination needs review before installation.")
    for path, signature in items.items():
        owned(path,signature)
    if enable:
        owned(OLD_LOGIN, "X-EdgePad-Owner=edgepad-v2")
        if OLD_LOGIN.exists() and SAVED_LOGIN.exists() and OLD_LOGIN.read_bytes()!=SAVED_LOGIN.read_bytes():
            raise RuntimeError("The v2 startup entry changed. Both copies have been preserved.")
        prefs = initial_settings()
        source = Path(__file__).resolve().read_text()
        compile(source,str(APP_SCRIPT),"exec")
    elif not any(f.exists() for f in items):
        return "EdgePad 3 is already removed."
    affected = list(items)
    if enable and not PREFS.exists():
        affected.append(PREFS)
    if (enable and OLD_LOGIN.exists()) or (not enable and SAVED_LOGIN.exists() and not OLD_LOGIN.exists()):
        affected.append(OLD_LOGIN)
    saved = {f:(f.read_text() if f.exists() else None) for f in affected}
    try:
        if enable:
            if not PACKAGED:
                write_atomic(APP_SCRIPT,source)
                write_atomic(APP_ICON,ICON_SVG)
                write_atomic(APP_ENTRY,desktop_file(APP_SCRIPT,False))
            if not PREFS.exists():
                save_prefs(prefs)
            if OLD_LOGIN.exists():
                write_atomic(SAVED_LOGIN,OLD_LOGIN.read_text())
                OLD_LOGIN.unlink()
            set_login(True)
            status = set_osd(True) if desktop_kind() == "gnome" else (
                "Plasma controls enabled." if desktop_kind() == "kde" else "Desktop notifications enabled.")
            return ("EdgePad 3 installed. "+status+"\n"
                    "Open EdgePad from Applications to test the dials or change gestures.")
        if SAVED_LOGIN.exists() and not OLD_LOGIN.exists():
            write_atomic(OLD_LOGIN,SAVED_LOGIN.read_text())
            SAVED_LOGIN.unlink()
        for f in (LOGIN, *local_files):
            f.unlink(missing_ok=True)
        if (EXT/"metadata.json").exists() or (EXT/"extension.js").exists():
            set_osd(False)
        return ("EdgePad user integration removed. Your preferences and optional cursor filter are preserved. "
                "Sign in again to finish.")
    except Exception:
        for path, old in reversed(list(saved.items())):
            if old is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_text()!=old:
                write_atomic(path,old)
        raise


def test_dials(desktop, wait=time.sleep):
    if not desktop.connected():
        raise RuntimeError("GNOME controls are offline. Sign out and back in after installation.")
    # Only exercise the display method, never send a change to the device.
    for kind,start,end in (("volume",25,64),("brightness",41,88)):
        desktop.bridge("Show","(si)",(kind,start))
        wait(.25)
        desktop.bridge("Show","(si)",(kind,end))
        wait(.95)

def run(device, band, desktop, prefs=None, graphical=False):
    live = desktop is not None
    prefs = prefs or Settings(band=band)
    if live and desktop.locked():
        raise RuntimeError("Unlock the desktop before starting.")
    if FILTER.is_file() and FILTER.read_text() != filter_code(prefs):
        print("Filter settings differ. Update the cursor filter and sign in again.", flush=True)
    child = spawn_reader(device, band, prefs)
    try:
        if child.stdout.readline().strip() != "READY":
            raise RuntimeError("Reader could not start. Try --preview in Terminal for details.")
        print("LIVE • controls enabled" if live else "PREVIEW • prints gestures only",flush=True)
        print(f"Start within {band} mm of an edge. Avoid corners. Left • {LEFT_NAMES[LEFT.index(prefs.left)]}",flush=True)
        if live and desktop_kind() == "gnome" and (prefs.feedback or prefs.left=="workspace") and not desktop.connected():
            print("GNOME controls offline. Sign out and back in after installation.", flush=True)
        if not graphical:
            print("Press Ctrl+C to stop.", flush=True)
        failed, last_id, total = None, None, 0
        for line in child.stdout:
            stamp, serial, edge, delta = json.loads(line)
            if serial==failed or time.monotonic()-stamp > .45:
                continue
            if serial != last_id:
                total = 0
                last_id = serial
            try:
                if live:
                    kind, value = desktop.apply(serial, edge, delta)
                    if kind=="seek":
                        total += value
                        value = total
                    if prefs.feedback:
                        try:
                            desktop.show(kind,value)
                        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
                            pass
                    text = feedback_label(kind,value) if value is not None else describe(edge,delta)
                else:
                    total += delta
                    text = describe(edge,total)
                print(f"GESTURE {edge} {text}" if graphical else text, flush=True)
            except (RuntimeError,OSError,subprocess.TimeoutExpired) as exc:
                print(f"Skipped • {exc}", file=sys.stderr, flush=True)
                failed = serial
        raise RuntimeError("Reader stopped. Restart after reconnecting.")
    finally:
        child.stdin.close()
        child.stdout.close()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.terminate()


def acquire_lock():
    # Share the v2 lock so old and new readers cannot apply each swipe twice.
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    fd = os.open(runtime/"edgepad-v2.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError("An EdgePad controller is already running. Stop the other instance first.") from None
    return fd

def pad_rect(width, height):
    scale = min((width-16)/121, (height-16)/73)
    return (width-121*scale)/2, (height-73*scale)/2, scale


def draw_pad(ctx, width, height, prefs, active="", message="", finger=None):
    """The same mm coordinate system drives the touchpad and the practice pad."""
    import cairo
    x0, y0, scale = pad_rect(width, height)
    if scale < 1:
        return
    ctx.save()
    ctx.translate(x0,y0)
    ctx.scale(scale,scale)
    def color(rgb,a=1):
        ctx.set_source_rgba(*(int(rgb[i:i+2],16)/255 for i in (0,2,4)),a)
    def rect(x,y,w,h,r):
        ctx.new_sub_path()
        for cx,cy,n in [(x+w-r,y+r,-1),(x+w-r,y+h-r,0),(x+r,y+h-r,1),(x+r,y+r,2)]:
            ctx.arc(cx,cy,r,n*math.pi/2,(n+1)*math.pi/2)
        ctx.close_path()
    def label(text,x,y,size,tint,bold=False,maxw=86):
        ctx.select_font_face("Adwaita Sans",cairo.FONT_SLANT_NORMAL,
                             cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        ctx.set_font_size(size)
        ext=ctx.text_extents(text)
        if ext.width>maxw:
            ctx.set_font_size(size*maxw/ext.width)
            ext=ctx.text_extents(text)
        ctx.move_to(x-ext.width/2-ext.x_bearing,y-ext.height/2-ext.y_bearing)
        color(tint)
        ctx.show_text(text)
    rect(0,0,121,73,5)
    grad=cairo.LinearGradient(0,0,100,70)
    grad.add_color_stop_rgb(0,.15,.19,.26)
    grad.add_color_stop_rgb(1,.07,.09,.14)
    ctx.set_source(grad)
    ctx.fill_preserve()
    ctx.set_line_width(.36)
    color("677386")
    ctx.stroke()
    band=prefs.band
    for edge,tint,txt,xx,yy,vertical in (
        ("brightness","FFD37A","−     Brightness     +",60.5,band/2,False),
        ("volume","73E0CA","−      Volume      +",121-band/2,36.5,True),
        ("seek","97C5FF",f"←    Seek  {prefs.seek_step} s    →",60.5,73-band/2,False),
        (prefs.left,"C5ABFF" if prefs.left!="off" else "9CA9BC",
         ("Off","Pause    /    Play","Previous    /    Next","−    Speed    +","‹   Workspaces   ›")[LEFT.index(prefs.left)],
         band/2,36.5,True)):
        ctx.save()
        ctx.translate(xx,yy)
        if vertical:
            ctx.rotate(-math.pi/2)
        length=(73 if vertical else 121)-band*2-1
        thick=band-1
        rect(-length/2,-thick/2,length,thick,min(2,thick/2))
        on=edge==active and edge!="off"
        color(tint,.94 if on else (.06 if edge=="off" else .16))
        ctx.fill()
        label(txt,0,0,min(3.85,thick*.77),"111925" if on else tint,True,length-3)
        ctx.restore()
    label(message or "Try an edge",60.5,32,5.6,"F3F7FF",True,90)
    label("Drag along a coloured strip" if not message else "EdgePad   /   121 × 73 mm",
          60.5,41,3.5,"BAC7DB")
    if finger:
        ctx.arc(*finger,2.4,0,math.tau)
        color("FAFCFF",.86)
        ctx.fill_preserve()
        ctx.set_line_width(.5)
        color("172032",.9)
        ctx.stroke()
    ctx.restore()

def launch_gui(prefs, autostart=False):
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_foreign("cairo")
    from gi.repository import Adw, Gtk, Gdk, Gio, GLib
    if Adw.get_major_version() == 1 and Adw.get_minor_version() < 4:
        raise RuntimeError("EdgePad needs libadwaita 1.4 or newer.")
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        raise RuntimeError("Open the control panel in a graphical desktop terminal.")

    class Panel(Adw.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app,title="EdgePad",default_width=648,default_height=855)
            self.proc = None
            self.closing = self.restart = False
            self.timer = 0
            self.tray = Tray(self.tray_clicked)
            self.finger = None
            self.active_edge = self.message = ""
            self.gnome = desktop_kind() == "gnome"
            self.view = Adw.ToolbarView()
            self.overlay = Adw.ToastOverlay()
            self.overlay.set_child(self.view)
            self.set_content(self.overlay)
            top = Adw.HeaderBar()
            top.set_title_widget(Adw.WindowTitle(title="EdgePad",subtitle="Touchpad controls  ·  3.2 beta"))
            self.quit_btn = Gtk.Button(label="Quit")
            self.quit_btn.connect("clicked",self.quit_app)
            top.pack_start(self.quit_btn)
            self.save_btn = Gtk.Button(label="Save")
            self.save_btn.connect("clicked",lambda *_:self.try_call(self.save))
            top.pack_end(self.save_btn)
            self.view.add_top_bar(top)
            self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14)
            self.body.set_margin_start(16)
            self.body.set_margin_end(16)
            self.body.set_margin_bottom(20)
            clamp = Adw.Clamp(maximum_size=620,child=self.body)
            scroller = Gtk.ScrolledWindow(child=clamp,hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.view.set_content(scroller)
            self.pad = Gtk.DrawingArea(content_height=281, hexpand=True)
            self.pad.set_draw_func(self.paint)
            drag = Gtk.GestureDrag()
            drag.connect("drag-begin",self.begin_drag)
            drag.connect("drag-update",self.update_drag)
            drag.connect("drag-end",self.end_drag)
            self.pad.add_controller(drag)
            self.body.append(self.pad)
            indicator = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
            self.bridge_label = Gtk.Label(label="Checking desktop controls…",wrap=True,hexpand=True,xalign=0)
            self.bridge_label.add_css_class("caption")
            self.test_btn = Gtk.Button(label="Test dials",valign=Gtk.Align.CENTER)
            self.test_btn.connect("clicked",self.dial_test)
            indicator.append(self.bridge_label)
            indicator.append(self.test_btn)
            self.test_btn.set_visible(self.gnome)
            self.body.append(indicator)
            self.options = Adw.PreferencesGroup(title="Gesture settings")
            self.body.append(self.options)
            self.rows = {}
            for key,title,unit in (
                ("band","Edge width","mm from each edge"),
                ("brightness_step","Brightness","% per 6 mm across the top"),
                ("volume_step","Volume","% per 5 mm on the right"),
                ("seek_step","Seek","seconds per 9 mm across the bottom")):
                row = Adw.SpinRow.new_with_range(*RANGES[key],1)
                row.set_title(title)
                row.set_subtitle(unit)
                row.set_value(getattr(prefs,key))
                row.connect("notify::value",self.refresh)
                self.options.add(row)
                self.rows[key] = row
            self.left = Adw.ComboRow(title="Left edge",model=Gtk.StringList.new(list(LEFT_NAMES)),
                                    selected=LEFT.index(prefs.left))
            self.left.connect("notify::selected",self.refresh)
            self.options.add(self.left)
            self.feedback = Adw.SwitchRow(title="Show feedback",active=prefs.feedback,
                subtitle="Show volume and brightness dials" if self.gnome else
                         "Show Plasma pop-ups" if desktop_kind() == "kde" else "Show desktop notifications")
            self.options.add(self.feedback)
            self.player = Adw.EntryRow(title="Player prefix • blank for automatic",text=prefs.player)
            self.options.add(self.player)
            integrations = Adw.PreferencesGroup(title="Desktop integration",
                description="Close the live window to keep gestures running. Return from the tray icon, if your desktop has a tray, or from Applications. Quit stops it for this session.")
            self.body.append(integrations)
            if not APP_SCRIPT.is_file():
                setup = Adw.ActionRow(title="Install EdgePad",subtitle="Add the app and background startup for your account.")
                self.setup_btn = Gtk.Button(label="Install",valign=Gtk.Align.CENTER)
                self.setup_btn.connect("clicked",lambda *_:self.try_call(self.setup))
                setup.add_suffix(self.setup_btn)
                integrations.add(setup)
            self.tools = {}
            for key,title,note in (
                ("login","Start at login","Start gestures in the background without a password prompt."),
                ("osd","GNOME controls","Enables the native dials and workspace switching. Sign out and back in after installation."),
                ("filter","Cursor filter  ·  PIXA3848 only","Reserves quick edge swipes even when EdgePad is closed. Update after changing the width or enabling the left edge.")):
                if key == "filter" and not FILTER.exists():
                    try:
                        if find_pad()[1:4] != (PAD_NAME,121,73):
                            continue
                    except (OSError, RuntimeError, ValueError):
                        continue
                if key == "osd" and not self.gnome:
                    continue
                row = Adw.ActionRow(title=title,subtitle=note)
                btn = Gtk.Button(valign=Gtk.Align.CENTER)
                btn.connect("clicked",self.install,key)
                self.tools[key] = btn
                row.add_suffix(btn)
                integrations.add(row)
            self.update = Gtk.Button(label="Update cursor filter")
            self.update.connect("clicked",lambda *_:self.try_call(lambda:self.filter_change(True)))
            self.body.append(self.update)
            self.sync_buttons()
            bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=9)
            for setter in [bar.set_margin_start,bar.set_margin_end,bar.set_margin_bottom,bar.set_margin_top]:
                setter(12)
            self.status = Gtk.Label(label="Practice with the diagram or preview your real touchpad.",
                                    wrap=True,justify=Gtk.Justification.CENTER)
            self.status.set_max_width_chars(62)
            self.status.add_css_class("caption")
            bar.append(self.status)
            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,homogeneous=True,spacing=8)
            self.preview = Gtk.Button(label="Preview")
            self.live = Gtk.Button(label="Start live")
            self.stop_btn = Gtk.Button(label="Stop",sensitive=False)
            self.live.add_css_class("suggested-action")
            self.preview.connect("clicked",lambda *_:self.try_call(lambda:self.start(False)))
            self.live.connect("clicked",lambda *_:self.try_call(lambda:self.start(True)))
            self.stop_btn.connect("clicked",lambda *_:self.stop())
            for b in (self.preview,self.live,self.stop_btn):
                actions.append(b)
            bar.append(actions)
            self.view.add_bottom_bar(bar)
            self.refresh()
            self.connect("close-request",self.close_panel)
            self.attempts = 0
            if autostart:
                GLib.timeout_add(2200,self.when_ready)
            else:
                GLib.idle_add(self.bridge_status)

        def setup(self):
            self.save()
            message = install_application()
            self.setup_btn.set_sensitive(False)
            self.sync_buttons()
            self.bridge_status()
            self.status.set_label(message)
            return "Sign out and back in to activate EdgePad." if self.gnome else "EdgePad installed."

        def when_ready(self):
            if self.closing or self.proc or self.get_visible():
                return False
            self.attempts += 1
            try:
                if Desktop().locked():
                    return True
            except (RuntimeError,GLib.Error):
                if self.attempts < 20:
                    return True
                self.status.set_label("Could not reach the desktop. Click Start live to try again.")
                self.present()
                return False
            self.bridge_status()
            self.try_call(lambda:self.start(True))
            if self.proc is None:
                self.present()
            return False

        def bridge_status(self):
            if desktop_kind() == "kde":
                self.bridge_label.set_label("KDE Plasma controls available")
                return False
            if not self.gnome:
                available = desktop_kind()=="xfce" and os.environ.get("XDG_SESSION_TYPE")=="x11" and Path(WMCTRL).is_file()
                self.bridge_label.set_label("Xfce workspaces available" if available else
                    "Workspace switching unavailable. Choose a media action for the left edge.")
                return False
            try:
                connected = Desktop().connected()
            except (RuntimeError,GLib.Error):
                connected = False
            if connected:
                self.bridge_label.set_label("GNOME controls connected")
            elif (EXT/"metadata.json").exists():
                self.bridge_label.set_label("Sign in again or enable EdgePad Controls in Extensions.")
            else:
                self.bridge_label.set_label("Install EdgePad to activate native dials and workspaces.")
            return False

        def dial_test(self,btn):
            btn.set_sensitive(False)
            def display():
                try:
                    test_dials(Desktop())
                    message = "Preview only. Your actual levels stayed the same."
                except (RuntimeError,GLib.Error) as exc:
                    message = str(exc)
                GLib.idle_add(self.test_done,message)
            threading.Thread(target=display,daemon=True).start()

        def test_done(self,message):
            if not self.closing:
                self.test_btn.set_sensitive(True)
                self.status.set_label(message)
                self.bridge_status()
            return False

        def snapshot(self):
            return Settings(**{key:round(row.get_value()) for key,row in self.rows.items()},
                left=LEFT[self.left.get_selected()],feedback=self.feedback.get_active(),
                player=self.player.get_text().strip())

        def refresh(self,*args):
            if not hasattr(self,"player"):
                return
            self.left.set_subtitle(("No action","Up plays, down pauses","Up skips forward, down goes back",
                                    "0.25× steps on supported players",
                                    "Up for next, down for previous. Travel 14 mm once per swipe.")[self.left.get_selected()])
            self.clear()

        def paint(self,widget,ctx,w,h):
            try:
                p = self.snapshot()
            except ValueError:
                p = prefs
            draw_pad(ctx,w,h,p,self.active_edge,self.message,self.finger)

        def clear(self):
            self.message = self.active_edge = ""
            self.finger = None
            self.pad.queue_draw()
            return False

        def fade(self):
            if self.timer:
                GLib.source_remove(self.timer)
            def done():
                self.timer = 0
                return self.clear()
            self.timer = GLib.timeout_add(1600,done)

        def begin_drag(self,gesture,x,y):
            if self.proc:
                return
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            self.clear()
            x0,y0,scale = pad_rect(self.pad.get_width(),self.pad.get_height())
            self.origin = ((x-x0)/scale,(y-y0)/scale,scale)
            try:
                p = self.snapshot()
            except ValueError:
                p = prefs
            self.swipe = make_swipe(121,73,p)
            self.delta = 0
            self.update_drag(gesture,0,0)

        def update_drag(self,gesture,dx,dy):
            if self.proc or not getattr(self,"swipe",None):
                return
            x,y,scale = self.origin
            x,y = x+dx/scale,y+dy/scale
            self.finger = (x,y) if 0<=x<=121 and 0<=y<=73 else None
            out = self.swipe.feed([(1,x,y)])
            if out:
                _,self.active_edge,delta = out
                self.delta += delta
                self.message = " ".join(describe(self.active_edge,self.delta).split())
            elif not self.message and not self.swipe.edge:
                self.message = "No shortcut"
            self.pad.queue_draw()

        def end_drag(self,*args):
            self.swipe = self.finger = None
            self.pad.queue_draw()
            self.fade()

        def try_call(self,fn):
            try:
                message = fn()
                if message:
                    self.overlay.add_toast(Adw.Toast(title=message))
            except (RuntimeError,OSError,ValueError,subprocess.TimeoutExpired) as e:
                self.status.set_label(str(e))
                if not self.get_visible():
                    self.present()
            return False

        def save(self):
            p = self.snapshot()
            save_prefs(p)
            if self.proc and self.mode=="Live":
                self.stop(restart=True)
                return "Settings applied"
            if FILTER.exists() and FILTER.read_text()!=filter_code(p):
                return "Saved. Update the cursor filter to match your changes."
            return "Gesture settings saved"

        def sync_buttons(self):
            for key,path in (("login",LOGIN),("filter",FILTER),("osd",EXT/"metadata.json")):
                if key not in self.tools:
                    continue
                self.tools[key].set_label(("Disable" if key=="login" else "Remove") if path.exists()
                                          else ("Enable" if key=="login" else "Install"))
            self.update.set_visible(FILTER.exists())

        def filter_change(self, enable):
            if enable:
                self.save()
            return set_filter(enable, self.snapshot() if enable else prefs)

        def install(self,btn,key):
            def change():
                if key=="filter":
                    return self.filter_change(not FILTER.exists())
                if key=="osd":
                    return set_osd(not (EXT/"metadata.json").exists())
                if not LOGIN.exists():
                    self.save()
                return set_login(not LOGIN.exists())
            self.try_call(change)
            self.sync_buttons()
            self.bridge_status()

        def running(self,active):
            for w in (self.preview,self.live,self.update,*self.tools.values()):
                w.set_sensitive(not active)
            for w in (self.options,self.save_btn):  # Saving applies changes to live gestures.
                w.set_sensitive(not active or self.mode=="Live")
            self.stop_btn.set_sensitive(active)
            if hasattr(self,"setup_btn"):
                self.setup_btn.set_sensitive(not active and not APP_SCRIPT.exists())
            self.clear()

        def start(self,live):
            if self.proc or self.closing:
                return
            p = self.snapshot()
            args = ["/usr/bin/python3","-I",str(Path(__file__).resolve()),
                    "--live" if live else "--preview","--panel",
                    "--left",p.left,"--player",p.player,"--feedback" if p.feedback else "--quiet"]
            for key in RANGES:
                args += ["--"+key.replace("_","-"),str(getattr(p,key))]
            self.proc = proc = subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            self.mode = "Live" if live else "Preview"
            self.running(True)
            self.status.set_label("Opening the touchpad…")
            def receive():
                for line in proc.stdout:
                    GLib.idle_add(self.received,proc,line.strip())
                proc.stdout.close()
                GLib.idle_add(self.finished,proc,proc.wait())
            threading.Thread(target=receive,daemon=True).start()

        def received(self,proc,line):
            if proc is not self.proc or self.closing:
                return False
            if line.startswith("GESTURE "):
                _,self.active_edge,self.message = line.split(" ",2)
                self.message = " ".join(self.message.split())
                self.status.set_label(f"{self.mode}  ·  {self.message}")
                self.pad.queue_draw()
                self.fade()
            elif line:
                if line.startswith("LIVE "):
                    self.tray.show()
                self.status.set_label(f"{self.mode}  ·  {line[:210]}")
            return False

        def finished(self,proc,code):
            if proc is self.proc and not self.closing:
                self.proc = None
                self.running(False)
                if self.restart and code in (0,-signal.SIGTERM):
                    self.restart = False
                    self.try_call(lambda:self.start(True))
                    if self.proc:
                        return False
                self.tray.hide()
                if code and not self.get_visible():
                    self.present()
                if code in (0,-signal.SIGTERM):
                    self.status.set_label("Stopped. You can change the settings now.")
            return False

        def tray_clicked(self,token):
            if self.get_visible() and self.is_active():
                self.close_panel()
                return
            if token:
                self.set_startup_id(token)  # Lets Wayland raise the window.
            self.bridge_status()
            self.present()

        def stop(self,restart=False):
            self.restart = restart
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                self.status.set_label("Stopping…")

        def quit_app(self,*args):
            self.closing = True
            self.tray.hide()
            self.stop()
            self.get_application().quit()

        def close_panel(self,*args):
            if self.proc and self.mode=="Live":
                self.set_visible(False)
                return True
            self.quit_app()
            return True

    app = Adw.Application(application_id=APP_ID,flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
    def activate(a):
        if hasattr(a,"panel"):
            a.panel.bridge_status()
            a.panel.present()
            return
        a.hold()
        a.panel = Panel(a)
        if not autostart:
            a.panel.present()

    def shutting_down(a):
        if hasattr(a,"panel"):
            a.panel.stop()
    app.connect("activate",activate)
    app.connect("shutdown",shutting_down)
    return app.run([])

def main():
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version",action="version",version="EdgePad 3.2.0-beta.1")
    mode = parser.add_mutually_exclusive_group()
    for flag,help_text in [
        ("setup","install or update EdgePad, enable touchpad access once and start it"),
        ("remove-access","remove this account’s EdgePad touchpad permission"),
        ("install","install EdgePad, native dials and background startup for this user"),
        ("uninstall","remove version 3 and restore the previous startup entry"),
        ("gui","open or return to the EdgePad settings window"),
        ("background","start live and keep the panel hidden"),
        ("test-dials","preview the GNOME dials without changing levels"),
        ("check","inspect the touchpad, player, audio and screen (default)"),
        ("demo","simulate swipes without touching hardware"),
        ("preview","report real swipes without controlling anything"),
        ("live","control your session until Ctrl+C"),
        ("save","save these options for future runs"),
        ("reset-settings","reset saved gesture settings"),
        ("install-filter","install or update the optional PIXA3848 filter for this user"),
        ("remove-filter","remove cursor filter, then sign out and back in"),
        ("install-osd","install the GNOME controls"),
        ("remove-osd","remove GNOME controls"),
        ("enable-login","start the control panel in Live mode at login"),
        ("disable-login","turn off automatic startup")]:
        mode.add_argument("--"+flag,action="store_true",help=help_text)
    mode.add_argument("--read-fd",nargs="+",help=argparse.SUPPRESS)
    # The older panel may be running while the installed script is updated.
    parser.add_argument("--panel","--graphical-auth",action="store_true",help=argparse.SUPPRESS)
    for key,(lo,hi) in RANGES.items():
        unit = "mm" if key=="band" else ("seconds" if key=="seek_step" else "percent")
        parser.add_argument("--"+key.replace("_","-"),type=int,metavar="N",
                            help=f"{lo}–{hi} {unit}, default {getattr(Settings(),key)}")
    parser.add_argument("--left", choices=LEFT,help="left action (default workspace)")
    parser.add_argument("--player",help="player prefix from --check, such as firefox")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--quiet",dest="feedback",action="store_false",help="hide on-screen feedback")
    group.add_argument("--feedback",dest="feedback",action="store_true",help="show on-screen feedback")
    parser.set_defaults(feedback=None)
    opt = parser.parse_args()
    if os.geteuid()==0:
        raise RuntimeError("Run EdgePad as your normal desktop user.")
    if opt.read_fd:
        if len(opt.read_fd) not in (4,5):
            parser.error("Bad detector arguments.")
        return reader(*map(int,opt.read_fd[:4]),*opt.read_fd[4:])
    if opt.setup:
        return setup_application()
    if opt.remove_access:
        return remove_access()
    if opt.install or opt.uninstall:
        if opt.uninstall and access_rule_path().exists():
            remove_access()
        return print(install_application(opt.install))
    if opt.test_dials:
        return test_dials(Desktop())
    if opt.reset_settings:
        save_prefs(Settings())
        print("Restored defaults. Optional GNOME integrations are unchanged.")
        return
    if opt.disable_login:
        return print(set_login(False))
    if opt.remove_filter:
        return print(set_filter(False, Settings()))
    if opt.remove_osd:
        return print(set_osd(False))
    prefs = replace(load_prefs(), **{k:getattr(opt,k) for k in asdict(Settings())
                                     if getattr(opt,k) is not None})
    if opt.gui or opt.background:
        return launch_gui(prefs,opt.background)
    if opt.install_osd:
        return print(set_osd(True))
    if opt.install_filter:
        return print(set_filter(True,prefs))
    if opt.enable_login:
        return print(set_login(True))
    if opt.save:
        save_prefs(prefs)
        return print("Saved", PREFS)
    if opt.demo:
        return demo(prefs)
    device = find_pad()
    node,name,w,h,_ = device
    print(f"Touchpad    {name}   {w} × {h} mm   {node}",flush=True)
    desktop = None
    if not opt.preview:
        from gi.repository import GLib
        try:
            desktop = Desktop(prefs.player)
        except GLib.Error as exc:
            raise RuntimeError(f"Use a local desktop terminal. {exc.message}") from None
    if opt.preview or opt.live:
        if not Path(node).exists():
            raise RuntimeError(f"{node} unavailable. Run from a local desktop terminal.")
        lock = acquire_lock()
        def stop(*args):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM,stop)
        try:
            return run(device,prefs.band,desktop,prefs,opt.panel)
        finally:
            os.close(lock)
    print("Access     ", "Ready" if os.access(node,os.R_OK) else "Run --setup once in Terminal")
    check(desktop)
    print("Desktop    ", desktop_kind(), os.environ.get("XDG_SESSION_TYPE","unknown"))
    if desktop_kind() == "gnome":
        print("GNOME       Controls active" if desktop.connected() else "GNOME       Controls offline. Sign in again after setup.")
    elif desktop_kind() == "kde":
        try:
            print("Workspaces ", len(desktop.get(KWIN, "/VirtualDesktopManager", KDESKTOPS, "desktops")), "Plasma desktops")
        except RuntimeError as exc:
            print("Workspaces ", exc)
    else:
        print("Workspaces ", "Xfce X11 ready" if desktop_kind()=="xfce" and os.environ.get("XDG_SESSION_TYPE")=="x11" and Path(WMCTRL).is_file() else "Choose a media action for the left edge.")
    print(f"Defaults    {prefs.band} mm strips   Left • {LEFT_NAMES[LEFT.index(prefs.left)]}")
    print("Installed   Filter",FILTER.exists(),"  Indicator",(EXT/"metadata.json").exists(),
          "  Login",LOGIN.exists())


if __name__ == "__main__":
    try:
        try:
            sys.exit(main())
        except Exception as error:
            if type(error).__name__ in ("Error","GError") and "gi." in type(error).__module__:
                raise RuntimeError(str(error)) from None
            raise
    except KeyboardInterrupt:
        if "--read-fd" not in sys.argv:
            print("\nEdgePad stopped.")
    except BrokenPipeError:
        pass
    except ImportError as exc:
        sys.exit(f"Missing dependency ({exc}). Check python3-pyudev, python3-gobject, libevdev, wireplumber and libadwaita.")
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"EdgePad • {exc}")
