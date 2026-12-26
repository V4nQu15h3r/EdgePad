import ast,sys,os,unittest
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
        self.state=dict(Panel=MagicMock(),Desktop=MagicMock(),autostart=True)
        for obj,key in ((ui,'activate'),(ui,'shutting_down'),(panel,'when_ready'),(panel,'close_panel'),(panel,'quit_app')):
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
