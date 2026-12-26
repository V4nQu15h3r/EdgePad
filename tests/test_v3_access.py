"""EdgePad v3 access tests. Use no privileges and open no input devices."""
from contextlib import redirect_stdout
import io
import os
import json
import stat
import subprocess
import sys
import time
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import edgepad as e


class Access(unittest.TestCase):
    def setUp(self):
        self.dev = ('/dev/input/event5',e.PAD_NAME,121,73,os.makedev(13,69))
        self.props = b'E:ID_INPUT_TOUCHPAD=1\nE:ID_INPUT_TOUCHPAD_INTEGRATION=internal\n'

    def test_no_arbitrary_paths(self):
        with patch.object(e.os,'open') as opened:
            for path in ['/dev/input/../zero','/dev/input/mouse1','/tmp/test','/dev/input/event5;true']:
                with self.assertRaisesRegex(RuntimeError,'Invalid touchpad'):
                    e.open_pad((path,*self.dev[1:]))
            opened.assert_not_called()

    def test_readonly(self):
        info = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=self.dev[4])
        with patch.object(e.os,'open',return_value=7) as opened, patch.object(e.os,'fstat',return_value=info), \
                patch.object(e.Path,'read_bytes',return_value=self.props):
            self.assertEqual(e.open_pad(self.dev),7)
            opened.assert_called_once_with(self.dev[0],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)

    def test_no_keyboard_or_reassigned_device(self):
        for add,number,mode in [(b'E:ID_INPUT_KEYBOARD=1',69,stat.S_IFCHR),
                                (b'E:ID_INPUT_KEY=1',69,stat.S_IFCHR),
                                (b'',70,stat.S_IFCHR), (b'',69,stat.S_IFREG)]:
            info=SimpleNamespace(st_mode=mode,st_rdev=os.makedev(13,number))
            with patch.object(e.os,'open',return_value=7),patch.object(e.os,'fstat',return_value=info), \
                    patch.object(e.Path,'read_bytes',return_value=self.props+add),patch.object(e.os,'close') as close:
                with self.assertRaises(RuntimeError):
                    e.open_pad(self.dev)
                close.assert_called_once_with(7)

    def test_denied_never_authenticates(self):
        for desktop in [None,MagicMock(locked=lambda:False)]:
            for graphical in (True,False):
                with patch.object(e.os,'open',side_effect=PermissionError), \
                        patch.object(e.subprocess,'Popen') as pp, patch.object(e.subprocess,'run') as run:
                    with self.assertRaisesRegex(RuntimeError,'--setup'):
                        e.run(self.dev,10,desktop,graphical=graphical)
                    pp.assert_not_called()
                    run.assert_not_called()

    def test_preview_no_actions(self):
        event=json.dumps([time.monotonic(),1,'volume',6])
        fake=MagicMock()
        fake.stdout=io.StringIO('READY\n'+event+'\n')
        out=io.StringIO()
        with redirect_stdout(out),patch.object(e,'spawn_reader',return_value=fake),patch.object(e,'adjust_volume') as vol:
            with self.assertRaisesRegex(RuntimeError,'Reader stopped'):
                e.run(self.dev,7,None)
            self.assertIn('+6%',out.getvalue())
            vol.assert_not_called()
            fake.stdin.close.assert_called_once()

    def test_unsupported_pad_never_authenticates(self):
        with patch.object(e.subprocess,'run') as run:
            with self.assertRaises(RuntimeError):
                e.change_access((self.dev[0],'Other',*self.dev[2:]),True)
            run.assert_not_called()

    def test_existing_install_authorises_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Path(tmp)/'edgepad.py'
            entry=Path(tmp)/'existing.desktop'
            app.write_text('# EdgePad 3 • Fedora Workstation')
            entry.write_text('My existing launcher')
            with patch.multiple(e,APPDIR=Path(tmp),APP_SCRIPT=app,APP_ENTRY=entry,EXT=Path(tmp)/'ext'), \
                    patch.object(e,'find_pad',return_value=self.dev), \
                    patch.object(e,'open_pad',side_effect=[PermissionError,os.open(os.devnull,0),os.open(os.devnull,0)]), \
                    patch.object(e,'change_access') as change,patch.object(e.subprocess,'Popen') as launch, \
                    redirect_stdout(io.StringIO()):
                e.setup_application()
                e.setup_application()
            change.assert_called_once_with(self.dev,True)
            self.assertEqual(launch.call_count,2)
            self.assertEqual(launch.call_args.args[0],['/usr/bin/python3','-I',str(app),'--background'])
            self.assertEqual(app.read_bytes(),Path(e.__file__).read_bytes())
            self.assertEqual(entry.read_text(),'My existing launcher')

    def test_setup_cancelled(self):
        with patch.object(e,'find_pad',return_value=self.dev),patch.object(e,'open_pad',side_effect=PermissionError), \
                patch.object(e,'change_access',side_effect=RuntimeError('cancelled')), \
                patch.object(e,'write_atomic') as write,patch.object(e.subprocess,'Popen') as launch:
            with self.assertRaisesRegex(RuntimeError,'cancelled'):
                e.setup_application()
            write.assert_not_called()
            launch.assert_not_called()


class RuleTest(unittest.TestCase):
    """Run the setup helper against a temporary directory and test file only."""
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.node=self.root/'event5'
        self.node.touch(mode=0o660)
        self.rule=self.root/'99-edgepad-pixa3848-1000.rules'
        self.flags='DEVNAME='+str(self.node)+'\nID_INPUT_TOUCHPAD=1\nID_INPUT_TOUCHPAD_INTEGRATION=internal\n'
        self.expected=e.PAD_RULE.replace('@UID@','1000')
        device=self.root/'input/event5/device'
        device.mkdir(parents=True)
        (device/'name').write_text(e.PAD_NAME)
        self.script=e.RULE_ADMIN.replace('/etc/udev/rules.d/',str(self.root)+'/').replace(
            "'/dev/input/'",repr(str(self.root)+'/')).replace("'/sys/class/input'",repr(str(self.root/'input')))
        self.assertNotIn('/etc/udev/',self.script)
        self.assertNotIn("node = '/dev",self.script)

    def simulate(self,action,trigger=True,event='event5'):
        real_run=subprocess.run
        def fake_run(args,**kwargs):
            if args[:2]==['/usr/bin/udevadm','info']:
                return SimpleNamespace(stdout=self.flags)
            if args[:2]==['/usr/bin/udevadm','control']:
                self.assertEqual(args[2:],[ '--reload' ])
                return
            if args[:2]==['/usr/bin/udevadm','trigger']:
                self.assertEqual(args[2:],['--action=change','--settle',str(self.root/'input/event5')])
                if trigger:
                    self.assertEqual(self.rule.read_text(),self.expected)
                    real_run(['/usr/bin/setfacl','-m','u:1000:r--',self.node],check=True)
                return
            if args[0]=='/usr/bin/udevadm':
                self.assertEqual(args[1],'verify')
            else:
                self.assertIn(args[0],('/usr/bin/getfacl','/usr/bin/setfacl'))
                self.assertEqual(args[-1],str(self.node))
            return real_run(args,**kwargs)
        with patch.dict(os.environ,{'SUDO_UID':'1000'}),patch.object(sys,'argv',['helper',action,event]), \
                patch.object(subprocess,'run',side_effect=fake_run):
            exec(self.script,{})

    def test_setup_repeat_remove(self):
        self.simulate('enable')
        self.simulate('enable')
        self.assertEqual(stat.S_IMODE(self.rule.stat().st_mode),0o644)
        self.assertIn('user:1000:r--',subprocess.check_output(['getfacl','-cpn',self.node],text=True).splitlines())
        self.simulate('remove')
        self.assertFalse(self.rule.exists())
        self.assertNotIn('user:1000:',subprocess.check_output(['getfacl','-cpn',self.node],text=True))

    def test_remove_missing_hardware(self):
        self.rule.write_text(e.PAD_RULE.replace('@UID@','1000'))
        self.node.unlink()
        with self.assertRaises(SystemExit) as done:
            self.simulate('remove',event='offline')
        self.assertEqual(done.exception.code,0)
        self.assertFalse(self.rule.exists())

    def test_invalid_event(self):
        for name in ('offline','../event0','mouse0','event0/..'):
            with self.assertRaisesRegex(SystemExit,'Invalid EdgePad'):
                self.simulate('enable',event=name)
        self.assertFalse(self.rule.exists())

    def portable(self):
        dev=self.root/'input/event5/device'
        (dev/'name').write_text('Test touchpad')
        (dev/'id').mkdir()
        self.rule=self.root/'99-edgepad-internal-1000.rules'
        self.expected=e.PORTABLE_RULE.replace('@UID@','1000')
        for key, token, value in [('bustype','BUS','0018'),('vendor','VENDOR','04f3'),('product','PRODUCT','1234')]:
            (dev/'id'/key).write_text(value)
            self.expected=self.expected.replace('@'+token+'@',value)

    def test_portable_identity(self):
        self.portable()
        self.simulate('enable')
        self.assertEqual(self.rule.read_text(),self.expected)
        self.simulate('remove')
        self.assertFalse(self.rule.exists())

    def test_reject_device_text(self):
        self.portable()
        (self.root/'input/event5/device/id/vendor').write_text('not-hex')
        with self.assertRaisesRegex(SystemExit,'identifier'):
            self.simulate('enable')
        self.assertFalse(self.rule.exists())

    def test_keyboard_never_granted(self):
        self.portable()
        self.flags+='ID_INPUT_KEYBOARD=1\n'
        with self.assertRaisesRegex(SystemExit,'dedicated internal'):
            self.simulate('enable')
        self.assertFalse(self.rule.exists())

    def test_conflict(self):
        self.rule.write_text('unrelated')
        for action in ('enable','remove'):
            with self.assertRaisesRegex(SystemExit,'unfamiliar'):
                self.simulate(action)
        self.assertEqual(self.rule.read_text(),'unrelated')

    def test_no_overwrite_acl(self):
        subprocess.run(['setfacl','-m','u:1000:rw-',self.node],check=True)
        with self.assertRaisesRegex(SystemExit,'existing touchpad permission'):
            self.simulate('enable')
        self.assertFalse(self.rule.exists())

    def test_no_access_rollback(self):
        with self.assertRaisesRegex(SystemExit,'did not grant'):
            self.simulate('enable',False)
        self.assertFalse(self.rule.exists())


if __name__=='__main__':
    unittest.main()
