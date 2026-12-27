"""No actual input access, sudo or desktop changes."""
import ctypes as ct
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from gi.repository import Gio, GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import edgepad as e


class GestureTest(unittest.TestCase):
    def setUp(self):
        self.sw = e.Swipe(121, 73)
        self.feed = self.sw.feed

    def move(self, x, y, i=8):
        return self.feed([(i,x,y)])

    def test_brightness_both_ways(self):
        self.move(60, 4)
        self.assertIsNone(self.move(65, 3))
        self.assertEqual(self.move(66, 4), (1, 'brightness', 4))
        self.assertEqual(self.move(48, 4), (1, 'brightness', -12))

    def test_seek(self):
        self.move(70, 71)
        self.assertEqual(self.move(52, 70), (1, 'seek', -10))
        self.feed([])
        self.move(70, 71)
        self.assertEqual(self.move(97, 70), (2, 'seek', 15))

    def test_volume(self):
        self.move(117, 35)
        self.assertEqual(self.move(117, 25), (1, 'volume', 6))
        self.assertEqual(self.move(117, 60), (1, 'volume', -21))

    def test_corners_left_and_center(self):
        for (x,y) in [(0,0),(0,73),(121,0),(121,73),(2,20),(30,30),(90,10)]:
            self.move(x, y)
            self.assertIsNone(self.move(88, 1))
            self.assertIsNone(self.move(20, 2))
            self.feed([])

    def test_gesture_leaves_strip(self):
        self.move(20, 3)
        self.assertIsNone(self.move(32, 15))
        self.assertIsNone(self.move(55, 4))

    def test_small_taps_and_diagonal(self):
        self.move(20, 2)
        self.assertIsNone(self.move(22, 2))
        self.assertIsNone(self.move(26, 8))
        self.assertIsNone(self.move(52, 2))

    def test_second_finger_cancels_until_lift(self):
        self.move(15, 5)
        self.assertIsNone(self.feed([(8,45,5),(9,22,5)]))
        self.assertIsNone(self.move(65, 4))
        self.feed([])
        self.move(33, 4)
        self.assertEqual(self.move(39, 4), (2, 'brightness', 4))

    def test_click_cancel(self):
        self.move(36, 70)
        self.assertIsNone(self.feed([(8,55,70)], True))
        self.assertIsNone(self.move(75,70))

    def test_contact_replacement(self):
        self.move(32, 4)
        self.assertIsNone(self.move(60, 4, 9))
        self.assertIsNone(self.move(70, 4, 9))

    def test_threshold_override(self):
        sw = e.Swipe(121,73,10)
        sw.feed([(1,30,9)])
        self.assertEqual(sw.feed([(1,51,9)]), (1,'brightness',12))


class LibevdevTest(unittest.TestCase):
    def setUp(self):
        # In-memory libevdev, no /dev or kernel registration.
        lib = self.lib = ct.CDLL('libevdev.so.2')
        lib.libevdev_new.restype=ct.c_void_p
        self.dev = ct.c_void_p(lib.libevdev_new())
        for c,low,high in [(47,0,4),(53,100,1310),(54,20,750),(57,0,65535),(55,0,2)]:
            info=(ct.c_int*6)(0,low,high,0,0,10)
            self.assertEqual(lib.libevdev_enable_event_code(self.dev,3,c,ct.byref(info)),0)
        self.assertEqual(lib.libevdev_enable_event_code(self.dev,1,0x110,None),0)
        def make_sensor(fd, ptr):
            ct.cast(ptr,ct.POINTER(ct.c_void_p))[0] = self.dev
            return 0
        lib.libevdev_new_from_fd = make_sensor
        with patch('edgepad.ct.CDLL',return_value=lib):
            self.pad=e.Sensor(-1,121,73)
        self.setslot=lambda i,c,v: lib.libevdev_set_slot_value(self.dev,i,c,v)

    def tearDown(self):
        self.lib.libevdev_free(self.dev)

    def test_full_frames(self):
        sw = e.Swipe(121,73)
        self.assertEqual(self.pad.frame(),([],False))
        self.setslot(2,57,99)
        self.setslot(2,53,500)
        self.setslot(2,54,710)
        self.assertEqual(self.pad.frame(),([(99,40,69)],False))
        sw.feed(*self.pad.frame())
        self.setslot(2,53,680)
        self.assertEqual(sw.feed(*self.pad.frame()),(1,'seek',10))
        self.setslot(3,57,100)
        self.assertEqual(len(self.pad.frame()[0]),2)
        self.setslot(2,55,2)
        self.assertTrue(self.pad.frame()[1])
        self.setslot(2,55,0)
        self.lib.libevdev_set_event_value(self.dev,1,0x110,1)
        self.assertTrue(self.pad.frame()[1])

    def test_real_reader_loop(self):
        # Exercise actual select/read/drain logic with simulated libevdev events.
        steps = iter([[(0,57,3),(0,53,990),(0,54,40)],[(0,53,810)],[(0,57,-1)],None])
        def nxt(dev, mode, ptr):
            changes = next(steps)
            if changes is None:
                return -11
            for change in changes:
                self.setslot(*change)
            ev = ct.cast(ptr,ct.POINTER(e.Event))[0]
            ev.kind=0
            ev.code=0
            return 0
        self.lib.libevdev_next_event=nxt
        out = io.StringIO()
        with patch('edgepad.select.select',side_effect=[([-1],[],[]),([0],[],[])]), redirect_stdout(out):
            self.pad.run(e.Swipe(121,73))
        ready, act=out.getvalue().splitlines()
        self.assertEqual(ready,'READY')
        self.assertEqual(json.loads(act)[1:],[1,'brightness',-12])


class FakeBus:
    def __init__(self):
        self.calls=[]
        self.value=520
        self.locked=False
        self.can_seek=True
        self.track='/m/a'
        self.pos=2_000_000
        self.status='Playing'
        self.players=['chromium.instance102']
        self.broken=()
        self.proxy=None

    def call_sync(self,name,path,iface,method,args,reply,flags,timeout,can):
        V=GLib.Variant
        self.calls.append((name,method,args.get_type_string(),args.unpack()))
        if method=='GetActive':
            return V('(b)',(self.locked,))
        if method=='ListNames':
            return V('(as)',(['org.gnome.Shell',*(e.MPRIS+p for p in self.players)],))
        if method=='Get':
            panel=dict(connector=V('s','eDP-1'),active=V('b',True),min=V('i',20),
                       max=V('i',1020),value=V('i',self.value))
            return V('(v)',(V('(uaa{sv})',(20,[{'connector':V('s','DP-5')},panel])),))
        if method=='GetAll':
            if name[len(e.MPRIS):] in self.broken:
                raise GLib.Error('Timeout was reached')
            extra={'kde:pid':V('i',77)} if self.proxy and name.endswith(self.proxy) else {}
            return V('(a{sv})',({'CanSeek':V('b',self.can_seek),'CanControl':V('b',True),
               'PlaybackStatus':V('s',self.status),'Position':V('x',self.pos),
               'Metadata':V('a{sv}',{'mpris:length':V('x',60_000_000),'mpris:trackid':V('o',self.track),**extra})},))
        if method=='GetConnectionUnixProcessID':
            return V('(u)',(77 if 'brave' in args.unpack()[0] else 5,))
        if method in ('Seek','SetBacklight'):
            return V('()',())
        raise ValueError(method)


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.bus=FakeBus()
        with patch.object(Gio,'bus_get_sync',return_value=self.bus):
            self.d=e.Desktop()

    def test_positive_seek(self):
        self.d.apply(1,'seek',5)
        self.assertEqual(self.bus.calls[-1][1:],('Seek','(x)',(5000000,)))

    def test_negative_seek(self):
        self.d.apply(1,'seek',-15)
        self.assertEqual(self.bus.calls[-1][1:],('Seek','(x)',(-15000000,)))

    def test_track_change(self):
        self.d.apply(1,'seek',5)
        self.bus.track='/m/b'
        with self.assertRaises(RuntimeError):
            self.d.apply(1,'seek',5)
        self.assertEqual(sum(c[1]=='Seek' for c in self.bus.calls),1)

    def test_paused(self):
        self.bus.status='Paused'
        self.d.apply(7,'seek',5)
        self.assertEqual(self.bus.calls[-1][1],'Seek')

    def test_near_end(self):
        self.bus.pos=58_500_000
        self.d.apply(1,'seek',10)
        self.assertEqual(self.bus.calls[-1][1:],('Seek','(x)',(1000000,)))

    def test_cannot_seek(self):
        self.bus.can_seek=False
        with self.assertRaises(RuntimeError):
            self.d.apply(1,'seek',5)
        self.assertFalse(any(c[1]=='Seek' for c in self.bus.calls))

    def test_prefer_playing_and_ambiguity(self):
        a={'CanSeek':True,'PlaybackStatus':'Playing'}
        b={'CanSeek':True,'PlaybackStatus':'Paused'}
        self.assertEqual(e.choose_player({'first':b,'second':a})[0],'second')
        for players in ({'a':a,'b':a},{'a':b,'b':b},{}):
            with self.assertRaises(RuntimeError):
                e.choose_player(players)

    def test_name_filter(self):
        self.d.player_filter='firefox'
        self.assertEqual(self.d.sessions(),{})
        self.d.player_filter='Chromium'
        self.assertEqual(len(self.d.sessions()),1)

    def test_playerctld_is_not_a_second_player(self):
        self.bus.players.append('playerctld')
        self.d.apply(1,'seek',5)
        self.assertEqual(self.bus.calls[-1][:2],(e.MPRIS+'chromium.instance102','Seek'))
        self.d.player_filter='playerctld'
        self.assertEqual(list(self.d.sessions()),[e.MPRIS+'playerctld'])

    def test_plasma_browser_integration_replaces_its_browser(self):
        self.bus.players=['brave.instance77','plasma-browser-integration']
        with self.assertRaisesRegex(RuntimeError,'Multiple'):
            self.d.apply(1,'seek',5)
        self.bus.proxy='plasma-browser-integration'
        self.d.apply(2,'seek',5)
        self.assertEqual(self.bus.calls[-1][:2],(e.MPRIS+'plasma-browser-integration','Seek'))
        self.bus.players.append('vlc')
        self.assertEqual(len(self.d.sessions()),2)
        self.d.player_filter='brave'
        self.assertEqual(list(self.d.sessions()),[e.MPRIS+'brave.instance77'])

    def test_unresponsive_player_does_not_block_others(self):
        self.bus.players.insert(0,'broken')
        self.bus.broken=('broken',)
        self.d.apply(1,'seek',5)
        self.assertEqual(self.bus.calls[-1][:2],(e.MPRIS+'chromium.instance102','Seek'))
        self.bus.players=['broken']
        with self.assertRaisesRegex(RuntimeError,'Timeout'):
            self.d.sessions()

    def test_backlight_in_both_directions(self):
        for value,delta,target in [(520,4,560),(520,-4,480),(95,-12,70),(1000,12,1020)]:
            self.bus.value=value
            self.d.apply(0,'brightness',delta)
            self.assertEqual(self.bus.calls[-1][1:],('SetBacklight','(usi)',(20,'eDP-1',target)))

    def test_below_floor(self):
        self.bus.value=40
        self.d.apply(0,'brightness',-4)
        self.assertNotEqual(self.bus.calls[-1][1],'SetBacklight')

    def test_volume(self):
        with patch('edgepad.subprocess.run',return_value=SimpleNamespace(returncode=0)) as mock:
            for delta,expected in [(6,'6%+'),(-9,'9%-')]:
                self.d.apply(1,'volume',delta)
                self.assertEqual(mock.call_args.args[0],[e.WPCTL,'set-volume','--limit','1.0',e.SINK,expected])

    def test_locked(self):
        self.bus.locked=True
        for action in e.STEPS:
            with self.assertRaisesRegex(RuntimeError,'locked'):
                self.d.apply(1,action,5)
        self.assertTrue(all(c[1]=='GetActive' for c in self.bus.calls))


if __name__=='__main__':
    unittest.main()
