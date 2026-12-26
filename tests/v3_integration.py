import json,os,sys,unittest,subprocess,tempfile
from pathlib import Path
from unittest.mock import patch,MagicMock
from gi.repository import Gio
sys.path.insert(0,'.')
assert os.environ['GSETTINGS_BACKEND']=='memory'
import edgepad as e
class App(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        b=Path(d.name)/'sample folder'
        app=b/'app'
        opts=patch.multiple(e, APPDIR=app, APP_SCRIPT=app/'edgepad.py',APP_ENTRY=b/'app.desktop',APP_ICON=b/'icon.svg',
            LOGIN=b/'login.desktop',OLD_LOGIN=b/'old.desktop',SAVED_LOGIN=app/'backup.txt',PREFS=b/'prefs.json',V2_SETTINGS=b/'v2.json',EXT=b/'osd',FILTER=b/'f.lua')
        opts.start()
        self.addCleanup(opts.stop)
        self.shell=Gio.Settings.new('org.gnome.shell')
        self.shell.set_strv('enabled-extensions',['alpha','beta'])
        self.shell.set_strv('disabled-extensions',[e.UUID,'other'])
        self.shell.set_boolean('disable-user-extensions', False)
        b.mkdir()
        e.OLD_LOGIN.write_text('Old launcher\nX-EdgePad-Owner=edgepad-v2\n')
        e.V2_SETTINGS.write_text(json.dumps(dict(left='off',band=7,volume_step=2,seek_step=20,brightness_step=3)))
    def test_fresh_installer(self):
        e.V2_SETTINGS.unlink()
        e.OLD_LOGIN.unlink()
        e.install_application()
        self.assertEqual(e.load_prefs(),e.Settings())
        self.assertIn('--background',e.LOGIN.read_text())
        self.assertIn('--gui',e.APP_ENTRY.read_text())
        self.assertEqual(e.APP_SCRIPT.read_bytes(),Path(e.__file__).read_bytes())
        self.assertEqual(self.shell.get_strv('enabled-extensions'),['alpha','beta',e.UUID])
        self.assertEqual(self.shell.get_strv('disabled-extensions'),['other'])
        subprocess.run(['desktop-file-validate',e.LOGIN,e.APP_ENTRY],check=True)
        self.assertEqual(json.loads((e.EXT/'metadata.json').read_text())['shell-version'],[str(v) for v in range(46,52)])
        self.assertFalse((e.EXT/'.pending').exists())
    def test_upgrade_and_reinstall(self):
        old=e.OLD_LOGIN.read_text(); original=e.V2_SETTINGS.read_text()
        e.install_application()
        self.assertFalse(e.OLD_LOGIN.exists())
        self.assertEqual(e.load_prefs(),e.Settings(volume_step=2,seek_step=20,brightness_step=3,band=10,left='workspace'))
        e.save_prefs(e.Settings(left='off',band=6))
        e.install_application()
        self.assertEqual(e.load_prefs(),e.Settings(left='off',band=6))
        self.assertEqual(self.shell.get_strv('enabled-extensions').count(e.UUID),1)
        e.install_application(False)
        self.assertEqual(e.OLD_LOGIN.read_text(),old)
        self.assertEqual(e.V2_SETTINGS.read_text(),original)
        self.assertFalse(e.LOGIN.exists())
        self.assertEqual(self.shell.get_strv('enabled-extensions'),['alpha','beta'])
    def test_conflict(self):
        e.OLD_LOGIN.write_text('custom entry')
        with self.assertRaises(RuntimeError):
            e.install_application()
        self.assertEqual(e.OLD_LOGIN.read_text(),'custom entry')
        self.assertFalse(e.APP_SCRIPT.exists())
    def test_locked_settings_roll_back(self):
        old=e.OLD_LOGIN.read_bytes()
        with patch.object(e,'set_shell_enabled',side_effect=RuntimeError('locked')):
            with self.assertRaises(RuntimeError):
                e.install_application()
        self.assertEqual(e.OLD_LOGIN.read_bytes(),old)
        self.assertFalse(any(q.exists() for q in (e.LOGIN,e.APP_SCRIPT,e.APP_ENTRY,e.PREFS,e.SAVED_LOGIN,e.APP_ICON)))
    def test_custom_settings(self):
        e.V2_SETTINGS.write_text(json.dumps(dict(band=9,left='playback')))
        e.install_application()
        self.assertEqual(e.load_prefs(),e.Settings(band=9,left='playback'))
    def test_global_preference(self):
        self.shell.set_boolean('disable-user-extensions',True)
        self.assertIn('User extensions are off',e.install_application())
        self.assertTrue(self.shell.get_boolean('disable-user-extensions'))
    def test_filter_geometry(self):
        self.assertIn('return "left",14 end', e.filter_code(e.Settings()))
        self.assertIn('return "left",12 end', e.filter_code(e.Settings(left='playback')))
    def test_larger_edges(self):
        for x,y,a,b,action in [(60,9,72,9,'brightness'),(112,35,112,55,'volume'),(57,64,39,64,'seek'),(9,54,9,34,'workspace')]:
            sw=e.make_swipe(121,73,e.Settings())
            sw.feed([(15,x,y)])
            self.assertEqual(sw.feed([(15,a,b)])[1],action)
    def test_workspace_once_per_finger(self):
        sw=e.make_swipe(121,73,e.Settings())
        self.assertIsNone(sw.feed([(1,6,52)]))
        self.assertIsNone(sw.feed([(1,6,39)]))
        self.assertEqual(sw.feed([(1,6,38)]),(1,'workspace',1))
        self.assertIsNone(sw.feed([(1,6,14)]))
        sw.feed([])
        sw.feed([(2,6,18)])
        self.assertEqual(sw.feed([(2,6,50)]),(2,'workspace',-1))
    def test_cancel_multi(self):
        sw=e.make_swipe(121,73,e.Settings())
        sw.feed([(1,5,52)])
        sw.feed([(1,6,48),(2,23,36)])
        self.assertIsNone(sw.feed([(1,6,24)]))
    def test_workspace_call(self):
        d=e.Desktop.__new__(e.Desktop)
        d.call=MagicMock(return_value=2)
        d.locked=lambda:False
        self.assertEqual(d.apply(1,'workspace',1),('workspace',2))
        d.call.assert_called_once_with('org.gnome.Shell',e.BUS_PATH,e.BUS_IFACE,'Move','(i)',(1,))
    def test_no_media_if_disconnected(self):
        d=e.Desktop.__new__(e.Desktop)
        d.bridge=MagicMock(side_effect=RuntimeError('no shell'))
        d.media=MagicMock()
        d.locked=lambda:False
        with self.assertRaisesRegex(RuntimeError,'Workspaces need'):
            d.apply(1,'workspace',-1)
        d.media.assert_not_called()
    def test_preview(self):
        d=MagicMock()
        e.test_dials(d,lambda _:None)
        self.assertEqual([a.args for a in d.bridge.call_args_list],[('Show','(si)',(k,v)) for k,v in
            [('volume',25),('volume',64),('brightness',41),('brightness',88)]])
        d.apply.assert_not_called()
        d.brightness.assert_not_called()
if __name__=='__main__':
    unittest.main()
