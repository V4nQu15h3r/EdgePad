"""Exercise desktop branches without changing the host or reading input."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
sys.path.insert(0, '.')
import edgepad as e
import stage

class Portability(unittest.TestCase):
    def setUp(self):
        desktop = patch.dict(os.environ, XDG_CURRENT_DESKTOP="XFCE", XDG_SESSION_TYPE="x11")
        desktop.start()
        self.addCleanup(desktop.stop)
        self.d = e.Desktop.__new__(e.Desktop)
        self.d.call = MagicMock()

    def test_detect_desktops(self):
        for value, kind in [('ubuntu:GNOME','gnome'),('GNOME','gnome'),('Xfce','xfce'),('KDE','kde'),('sway','other')]:
            with patch.dict(os.environ, XDG_CURRENT_DESKTOP=value):
                self.assertEqual(e.desktop_kind(),kind)

    def test_session_state(self):
        ok = dict(Active=True,LockedHint=False,Remote=False,Type='x11')
        for key,val in [('Active',False),('Remote',True),('Type','tty'),('LockedHint',True)]:
            self.d.call.return_value = {**ok,key:val}
            self.assertTrue(self.d.locked())
        self.d.call.return_value={}
        self.assertTrue(self.d.locked())
        for locked in (True,False):
            self.d.call.side_effect=[ok,locked]
            self.assertEqual(self.d.locked(),locked)

    def test_xfce_backlight(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(e,'BACKLIGHT',Path(tmp)):
            panel=Path(tmp)/'amdgpu_bl1'
            panel.mkdir()
            (panel/'brightness').write_text('100')
            (panel/'max_brightness').write_text('200')
            self.assertEqual(self.d.brightness(-10),('brightness',40))
            self.d.call.assert_called_once_with(e.LOGIND,e.SESSION_PATH,e.SESSION,'SetBrightness',
                                                '(ssu)',('backlight',panel.name,80))
            (Path(tmp)/'second').mkdir()
            with self.assertRaises(RuntimeError):
                self.d.brightness(10)

    def test_xfce_workspaces(self):
        result=SimpleNamespace(returncode=0,stdout='0  * Box\n1  - Projects\n')
        self.d.locked=lambda:False
        with patch.object(e.subprocess,'run',return_value=result) as run:
            self.assertEqual(self.d.apply(1,'workspace',1),('workspace',2))
            self.assertEqual(run.call_args.args[0],[e.WMCTRL,'-s','1'])
            run.reset_mock()
            self.assertEqual(self.d.apply(2,'workspace',-1),('workspace',1))
            self.assertEqual(run.call_count,1)
            with patch.dict(os.environ,XDG_SESSION_TYPE="wayland"), self.assertRaises(RuntimeError):
                e.x11_workspace(1)
            self.assertEqual(run.call_count,1)

    def test_kde_workspaces(self):
        state={'desktops':[(1,'b','Two'),(0,'a','One')],'current':'a'}
        def call(name,path,iface,method,sig='()',args=()):
            if method=='Set':
                state['current']=args[2]
            return state.get(args[1])
        self.d.call=call
        self.d.locked=lambda:False
        self.d.glib=SimpleNamespace(Variant=lambda sig,v:v)
        with patch.dict(os.environ,XDG_CURRENT_DESKTOP='KDE'):
            for step,shown in [(-1,1),(1,2),(1,2),(-1,1)]:
                self.assertEqual(self.d.apply(1,'workspace',step),('workspace',shown))

    def test_kde_brightness(self):
        displays={'display0':dict(IsInternal=False,MaxBrightness=100,Brightness=9),
                  'display1':dict(IsInternal=True,MaxBrightness=1000,Brightness=500)}
        def call(name,path,iface,method,sig='()',args=()):
            if method=='Get':
                return list(displays)
            return displays[path.rsplit('/',1)[1]] if method=='GetAll' else None
        self.d.call=MagicMock(side_effect=call)
        with patch.dict(os.environ,XDG_CURRENT_DESKTOP='KDE'):
            self.assertEqual(self.d.brightness(-10),('brightness',40))
        self.assertEqual(self.d.call.call_args.args,(e.KBRIGHT,e.KBRIGHT_PATH+'/display1',
                         e.KBRIGHT+'.Display','SetBrightness','(iu)',(400,1)))

    def test_kde_feedback(self):
        with patch.dict(os.environ,XDG_CURRENT_DESKTOP='KDE'):
            for kind,value,method,args in [('brightness',40,'brightnessChanged',(40,)),
                                           ('seek',-5,'showText',(e.ICONS['seek'],'Seek   -5 s'))]:
                self.d.show(kind,value)
                self.assertEqual(self.d.call.call_args.args[3::2],(method,args))

    def test_xfce_no_shell_settings(self):
        with patch.object(e,'set_osd',side_effect=AssertionError('unexpected GNOME change')):
            e.install_application()
            self.assertIn('XFCE;',e.LOGIN.read_text())
            self.assertFalse(e.EXT.exists())
            e.install_application(False)
            self.assertFalse(e.LOGIN.exists())

    def test_packaged_install_owns_no_system_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/'usr/lib/edgepad/edgepad.py'
            script.parent.mkdir(parents=True)
            script.write_text('# EdgePad 3 • package')
            with patch.multiple(e,PACKAGED=True,APP_SCRIPT=script):
                e.install_application()
                self.assertIn(str(script),e.LOGIN.read_text())
                self.assertFalse(e.APP_ENTRY.exists())
                e.install_application(False)
                self.assertEqual(script.read_text(),'# EdgePad 3 • package')

    def test_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            stage.stage(root)
            self.assertEqual((root/'usr/lib/edgepad/edgepad.py').read_bytes(), Path(e.__file__).read_bytes())
            self.assertIn('--gui',(root/'usr/bin/edgepad').read_text())
            self.assertFalse((root/'etc').exists())
            self.assertNotIn(str(Path.cwd()),(root/f'usr/share/applications/{e.APP_ID}.desktop').read_text())

if __name__=='__main__':
    unittest.main()
