import ast,signal,sys,os,unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from pathlib import Path
sys.path.insert(0,'.')
import edgepad as e
tree=ast.parse(Path(e.__file__).read_text())
ui=next(n for n in tree.body if getattr(n,"name","")=="launch_gui")
def body(node,name): return next(n for n in node.body if getattr(n,"name","")==name)
panel=body(ui,"Panel")
class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.state=dict(signal=signal,save_prefs=MagicMock(),FILTER=MagicMock(),Panel=MagicMock(),Desktop=MagicMock(),autostart=True)
        for obj,key in ((ui,'activate'),(ui,'shutting_down'),(panel,'when_ready'),(panel,'close_panel'),(panel,'quit_app'),
                         (panel,'finished'),(panel,'received'),(panel,'save'),(panel,'stop'),(panel,'tray_clicked')):
            exec(compile(ast.Module([body(obj,key)],type_ignores=[]),'app.py','exec'),self.state)
        self.app=SimpleNamespace(hold=MagicMock())
    def test_no_window_until_second_activation(self):
        self.state['activate'](self.app)
        self.app.panel.present.assert_not_called()
        self.app.hold.assert_called_once()
        self.state['activate'](self.app)
        self.app.panel.present.assert_called_once()
        self.state['Panel'].assert_called_once()
    def test_no_locked_start(self):
        win=MagicMock(closing=False,proc=None,attempts=0)
        win.get_visible.return_value=False
        self.state['Desktop'].return_value.locked.return_value=True
        self.assertTrue(self.state['when_ready'](win))
        win.start.assert_not_called()
    def test_background_starts_once(self):
        win=MagicMock(closing=False,proc=None,attempts=0)
        win.get_visible.return_value=False
        def execute(fn):
            fn()
            win.proc=object()
        win.try_call.side_effect=execute
        self.state['Desktop'].return_value.locked.return_value=False
        self.assertFalse(self.state['when_ready'](win))
        win.start.assert_called_once_with(True)
        win.present.assert_not_called()
    def window(self,**kw):
        win=MagicMock(closing=False,restart=False,mode='Live',**kw)
        win.stop.side_effect=lambda restart=False:self.state['stop'](win,restart)
        win.try_call.side_effect=lambda fn:fn()
        return win
    def test_tray_follows_live(self):
        proc=MagicMock()
        win=self.window(proc=proc)
        self.state['received'](win,proc,'PREVIEW • prints gestures only')
        win.tray.show.assert_not_called()
        self.state['received'](win,proc,'LIVE • controls enabled')
        win.tray.show.assert_called_once()
        self.state['finished'](win,proc,0)
        win.tray.hide.assert_called_once()
    def test_save_applies_to_live(self):
        proc=MagicMock()
        proc.poll.return_value=None
        win=self.window(proc=proc)
        win.start.side_effect=lambda live:setattr(win,'proc',object())
        self.assertEqual(self.state['save'](win),'Settings applied')
        proc.terminate.assert_called_once()
        self.state['finished'](win,proc,0)
        win.start.assert_called_once_with(True)
        win.tray.hide.assert_not_called()
        self.assertFalse(win.restart)
    def test_failed_restart_hides_tray(self):
        proc=MagicMock()
        win=self.window(proc=proc)
        win.restart=True
        self.state['finished'](win,proc,1)
        win.start.assert_not_called()
        win.tray.hide.assert_called_once()
    def test_tray_click(self):
        win=self.window()
        win.get_visible.return_value=False
        self.state['tray_clicked'](win,'token')
        win.set_startup_id.assert_called_once_with('token')
        win.present.assert_called_once()
        win.get_visible.return_value=win.is_active.return_value=True
        self.state['tray_clicked'](win,'')
        win.close_panel.assert_called_once()
    def test_close_hides(self):
        win=MagicMock(mode="Live")
        self.assertTrue(self.state['close_panel'](win))
        win.set_visible.assert_called_once_with(False)
        win.stop.assert_not_called()
    def test_quit_exits(self):
        win=MagicMock()
        self.state['quit_app'](win)
        win.stop.assert_called_once()
        win.get_application.return_value.quit.assert_called_once()
if __name__=='__main__': unittest.main()
