import ctypes as c
from pathlib import Path
li = c.CDLL("libinput.so.10")
li.libinput_path_create_context.restype=c.c_void_p
class Interface(c.Structure):
    _fields_=[("open_cb", c.c_void_p),("close_cb", c.c_void_p)]
op=c.CFUNCTYPE(c.c_int,c.c_char_p,c.c_int,c.c_void_p)(lambda *x:-13)
cl=c.CFUNCTYPE(None,c.c_int,c.c_void_p)(lambda *x:None)
iface=Interface(c.cast(op,c.c_void_p),c.cast(cl,c.c_void_p))
ctx=c.c_void_p(li.libinput_path_create_context(c.byref(iface),None))
assert ctx
li.libinput_log_set_priority(ctx,10)
li.libinput_plugin_system_append_path(ctx,bytes(Path("tests/plugin-simulation").resolve()))
li.libinput_plugin_system_load_plugins(ctx)
li.libinput_unref(ctx)
