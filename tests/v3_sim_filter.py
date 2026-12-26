from pathlib import Path
import subprocess
import sys
sys.path.insert(0,'.')
import edgepad as e
folder=Path('tests/plugin-simulation')
folder.mkdir(exist_ok=True)
pre="""libinput:register({1})
local host=libinput
local libinput={ callbacks={} }
function libinput:connect(name,cb) self.callbacks[name]=cb end
function libinput:timer_set_relative(t) self.delay=t end
function libinput:timer_cancel() self.delay=nil end
"""
post="""
local d={callbacks={},frames={}}
function d:info() return {vid=0x093a,pid=0x3848,bustype=evdev.BUS_I2C} end
function d:name() return "PIXA3848:00 093A:3848 Touchpad" end
function d:udev_properties() return {ID_INPUT_TOUCHPAD="1"} end
function d:absinfos()
return {[E.ABS_MT_SLOT]={maximum=4,minimum=0},[X]={minimum=0,maximum=1210},[Y]={minimum=0,maximum=730}}
end
function d:connect(name,cb) self.callbacks[name]=cb end
function d:prepend_frame(f) self.frames[#self.frames+1]=f end
libinput.callbacks["new-evdev-device"](d)
local send=d.callbacks["evdev-frame"]
assert(type(send)=="function","no handler")
local now=0
local function frame(f)
    now=now+8000
    local ret=send(d,f,now)
    if ret==nil then ret=f end
    if #ret>0 then d:prepend_frame(ret) end
end
local function down(x,y,k)
    frame({item(SLOT,k or 0),item(ID,now+1),item(X,x*10),item(Y,y*10),item(E.BTN_TOUCH,1)})
end
local function up(k)
    frame({item(SLOT,k or 0),item(ID,-1),item(E.BTN_TOUCH,0)})
end
local function move(x,y)
    frame({item(X,x*10),item(Y,y*10)})
end
local function expect(n,msg)
    assert(#d.frames==n,msg .. " got "..#d.frames.." expected "..n)
    d.frames={}
end
down(60,30) move(45,4) up() expect(3,"centre to edge")
down(90,2) move(70,3) move(67,3) up() expect(0,"brightness")
down(118,40) move(118,12) up() expect(0,"volume")
down(31,69) move(60,69) up() expect(0,"seek")
down(2,46) move(3,10) up() expect(@LEFTCOUNT@,"left")
down(2,1) move(3,2) up() expect(3,"corner")
down(60,2) up() expect(2,"tap")
down(61,3) assert(libinput.delay==180000) libinput.callbacks["timer-expired"](now+180000)
move(73,3) up() expect(3,"hold")
down(24,2) move(25,15) up() expect(3,"inward")
down(94,2) down(75,18,1) up(1) up(0) expect(4,"two fingers")
down(91,2) frame({item(E.BTN_LEFT,1)}) frame({item(E.BTN_LEFT,0)}) up() expect(4,"click")
down(19,2,2) move(57,3) up(2) expect(0,"slot change")
down(33,28) up() expect(2,"centre after filter")
down(82,1) move(52,1) down(57,3,1) up(1) up(0) expect(4,"multi transition")
local other={info=function() return {vid=5,pid=777} end,udev_properties=d.udev_properties,absinfos=d.absinfos}
libinput.callbacks["new-evdev-device"](other)
d.callbacks["device-removed"](d)
host:log_info("PASS: 15 filter cases")
"""
sim=folder/'93-edgepad-test.lua'
for left in ["off","playback","workspace"]:
    body=e.filter_code(e.Settings(left=left)).split("libinput:register({1})")[1]
    sim.write_text(pre+body+post.replace("@LEFTCOUNT@",'3' if left=="off" else '0'))
    try:
        r=subprocess.run([sys.executable,"tests/load_filter.py"],capture_output=True,text=True)
        print(left,r.stderr)
        assert 'PASS: 15 filter cases' in r.stderr
    finally:
        sim.unlink()
