import sys, unittest, tempfile, subprocess, io, os, json
from unittest.mock import patch, MagicMock
from pathlib import Path
from types import SimpleNamespace
from gi.repository import Gio,GLib
sys.path.insert(0,'.')
import edgepad as e
sys.modules['edgepad']=e
import test_v3_access, test_edgepad

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        base=Path(self.dir.name)
        opt=patch.multiple(e, APP_SCRIPT=base/'edgepad.py', LOGIN=base/'edgepad.desktop',EXT=base/'extension',PREFS=base/'prefs.json',FILTER=base/'filter.lua')
        opt.start()
        self.addCleanup(opt.stop)

    def test_roundtrip(self):
        self.assertEqual(e.load_prefs(),e.Settings())
        p=e.Settings(left='speed',feedback=False,player='firefox')
        e.save_prefs(p)
        self.assertEqual(e.load_prefs(),p)

    def test_limits(self):
        for params in [dict(volume_step=100),dict(band=13),dict(left='unsupported'),dict(seek_step=0),dict(player='a\nb'),dict(feedback=0)]:
            with self.assertRaises(ValueError):
                e.Settings(**params)

    def test_tuning(self):
        sw=e.make_swipe(121,73,e.Settings(band=11,seek_step=3,brightness_step=2,volume_step=4))
        for start,move,expected in [((20,9),(38,10),6),((20,65),(47,66),9),((117,30),(117,40),-8)]:
            sw.feed([(1,*start)])
            self.assertEqual(sw.feed([(1,*move)])[2],expected)
            sw.feed([])

    def test_single_playback_and_track(self):
        for left in ('playback','tracks'):
            sw=e.make_swipe(121,73,e.Settings(left=left))
            sw.feed([(1,2,58)])
            self.assertEqual(sw.feed([(1,2,46)]),(1,left,1))
            self.assertIsNone(sw.feed([(1,2,20)]))
            sw.feed([])
            sw.feed([(1,2,20)])
            self.assertEqual(sw.feed([(1,2,56)]),(2,left,-1))

    def test_speed(self):
        sw=e.make_swipe(121,73,e.Settings(left="speed"))
        sw.feed([(1,3,15)])
        self.assertEqual(sw.feed([(1,3,39)]),(1,'speed',-50))

    def test_owned(self):
        e.LOGIN.write_text('Someone else')
        for mode in (True,False):
            with self.assertRaises(RuntimeError):
                e.set_login(mode)
        self.assertEqual(e.LOGIN.read_text(),'Someone else')

    def test_login_entry(self):
        e.APP_SCRIPT.write_text("mock")
        e.set_login(True)
        subprocess.run(["desktop-file-validate",e.LOGIN],check=True)
        self.assertIn('--background',e.LOGIN.read_text())
        e.set_login(False)
        self.assertFalse(e.LOGIN.exists())

    def test_filter_other_pad(self):
        with patch.object(e,'find_pad',return_value=('x','Other',121,73,22)):
            with self.assertRaises(RuntimeError):
                e.set_filter(True,e.Settings())

    def test_filter_install_and_remove(self):
        with patch.object(e,'find_pad',return_value=('x','PIXA3848:00 093A:3848 Touchpad',121,73,22)):
            e.set_filter(True,e.Settings(band=9,left='speed'))
            self.assertIn('local band, left = 9, true',e.FILTER.read_text())
            e.set_filter(False,e.Settings())
            self.assertFalse(e.FILTER.exists())

    def test_osd_files(self):
        with patch.object(e,'set_shell_enabled',return_value=''):
            e.set_osd(True)
            self.assertFalse((e.EXT/'.pending').exists())
            self.assertEqual(json.loads((e.EXT/'metadata.json').read_text())['uuid'],e.UUID)
            (e.EXT/'user-note').write_text('keep')
            e.set_osd(False)
            self.assertEqual(list(e.EXT.iterdir()),[e.EXT/'user-note'])

    def test_lock(self):
        with patch.dict(os.environ,{'XDG_RUNTIME_DIR':self.dir.name}):
            fd=e.acquire_lock()
            try:
                with self.assertRaises(RuntimeError):
                    e.acquire_lock()
            finally:
                os.close(fd)
            os.close(e.acquire_lock())

    def test_old_panel_never_authenticates(self):
        with patch.object(sys,'argv',['edgepad.py','--preview','--graphical-auth']), \
                patch.object(e,'find_pad',return_value=('/dev/input/event5','Mock',121,73,3397)), \
                patch.object(e.Path,'exists',return_value=True), patch.object(e,'load_prefs',return_value=e.Settings()), \
                patch.object(e,'acquire_lock',return_value=7), patch.object(e.os,'close'), \
                patch.object(e.signal,'signal'), patch.object(e,'open_pad',side_effect=PermissionError), \
                patch.object(e.subprocess,'Popen') as popen, patch.object(e.subprocess,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'--setup'):
                e.main()
            popen.assert_not_called()
            run.assert_not_called()

    def test_read_child_args(self):
        with patch.object(e,'open_pad',return_value=9),patch.object(e.os,'close') as close,patch.object(e.subprocess,'Popen') as pp:
            e.spawn_reader(('/dev/input/event5','Mock',121,73,3397),7,e.Settings(left='playback'))
        cmd=pp.call_args.args[0]
        self.assertEqual(cmd[:2],['/usr/bin/python3','-I'])
        self.assertEqual(cmd[3:5],['--read-fd','9'])
        self.assertEqual(pp.call_args.kwargs['pass_fds'],(9,))
        close.assert_called_once_with(9)
        self.assertEqual(json.loads(cmd[-1])['left'],'playback')

class PlayerTests(unittest.TestCase):
    def setUp(self):
        with patch.object(Gio,'bus_get_sync',return_value=test_edgepad.FakeBus()):
            self.d=e.Desktop()
        self.d.call=MagicMock()
        self.d.locked=lambda:False
        self.info=dict(CanPlay=True,CanPause=True,CanGoNext=True,CanGoPrevious=True, PlaybackStatus='Playing',
                       CanSeek=False,MinimumRate=.25,MaximumRate=3.5,Rate=1.0)
        self.d.sessions=lambda:{e.MPRIS+'test':self.info}

    def test_transport(self):
        for i,(edge,n,action) in enumerate([('playback',1,'Play'),('playback',-1,'Pause'),('tracks',1,'Next'),('tracks',-1,'Previous')]):
            self.d.apply(i,edge,n)
            self.assertEqual(self.d.call.call_args.args[3],action)

    def test_speed(self):
        for i,(n,expect) in enumerate([(25,1.25),(250,2.0),(-150,0.5)]):
            self.assertEqual(self.d.apply(i,'speed',n),('speed',round(expect*100)))
            self.assertEqual(self.d.call.call_args.args[-1][2].unpack(),expect)

    def test_no_speed(self):
        self.info.update(MinimumRate=1.,MaximumRate=1.)
        with self.assertRaises(RuntimeError):
            self.d.apply(2,'speed',25)
        self.d.call.assert_not_called()

    def test_no_next(self):
        self.info.update(CanGoNext=False)
        with self.assertRaises(RuntimeError):
            self.d.apply(1,'tracks',1)
        self.d.call.assert_not_called()

    def test_notification(self):
        self.d.call.return_value=38
        with patch.object(e,'EXT',Path('tests/noextension')):
            for n in (45,55):
                self.d.show('brightness',n)
                call=self.d.call.call_args.args
                v=GLib.Variant(call[-2],call[-1]).unpack()
                self.assertEqual(v[1],0 if n==45 else 38)
                self.assertTrue(v[6]['transient'])
                self.assertEqual(v[6]['value'],n)

    def test_volume(self):
        with patch.object(e.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout="Volume: 0.47 [MUTED]")),patch.object(e,'EXT',Path('tests/noextension')):
            self.d.show('volume',None)
        self.assertIn('47%',self.d.call.call_args.args[-1][3])

    def test_osd(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(e,'EXT',Path(tmp)):
            (Path(tmp)/'extension.js').write_text(e.INDICATOR)
            self.d.show("seek",-30)
            self.assertEqual(self.d.call.call_args.args[3:6],('Show','(si)',('seek',-30)))

suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromModule(module) for module in (test_v3_access,test_edgepad,sys.modules[__name__])])
sys.exit(0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1)
