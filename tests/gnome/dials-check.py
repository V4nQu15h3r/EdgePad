from pathlib import Path
import sys
sys.path.insert(0, '.')
from edgepad import INDICATOR as s
s=s.replace("import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';","class Extension {}")
s=s.replace("import * as Main from 'resource:///org/gnome/shell/ui/main.js';", """
let shown=[], moves=[], current=1, headphones=false;
const Main={sessionMode:{isLocked:false,hasWorkspaces:true},modalCount:0,
    osdWindowManager:{showAll:(icon,label,level,max)=>shown.push([icon.to_string(),label,level,max])},
    wm:{actionMoveWorkspace:w=>{moves.push(w);current=w;}}};
const global={workspace_manager:{n_workspaces:3,get_active_workspace_index:()=>current,get_workspace_by_index:i=>i}};
""")
s=s.replace("import * as Volume from 'resource:///org/gnome/shell/ui/status/volume.js';","""
const Volume = {getMixerControl: () => ({
    get_default_sink:()=>({get_ports:()=>[1], get_port:()=>({port:headphones?'analog-output-headphones':'speaker'})}),
    get_vol_max_amplified:()=>150,get_vol_max_norm:()=>100})};
""")
s+="""
function check(c,desc) {if(!c)throw Error(desc);}
let controller=new EdgePadControls();
const obj=Gio.DBusExportedObject.wrapJSObject(schema,controller);
controller._sound = new Gio.Settings({schema_id:'org.gnome.desktop.sound'});
controller._sound.set_boolean('allow-volume-above-100-percent',true);
check(controller.Version()===3,'version');
controller.Show('volume',64);
controller.Show('brightness',88);
headphones=true;
controller.Show('volume',80);
controller.Show('muted',68);
controller.Show('seek',-15);
controller.Show('unknown',4);
check(shown.length===5,'unknown');
check(shown[0][1]==='Speaker' && shown[0][2]===0.64 && shown[0][3]===1.5,'speaker level');
check(shown[1][1]===null && shown[1][2]===0.88 && shown[1][3]===1,'brightness level');
check(shown[2][1]==='Headphones','headphones');
check(shown[3][2]===0,'mute state');
check(shown[4][1]==='-15 s','seek label');
check(controller.Move(1)===3,'next');
check(controller.Move(1)===3 && moves.length===1,'no wrap');
check(controller.Move(-1)===2 && moves.length===2,'previous');
check(controller.Move(7)===0,'invalid steps');
Main.modalCount=1;
check(controller.Move(-1)===0,'modal');
Main.modalCount=0;
Main.sessionMode.isLocked=true;
controller.Show('volume',40);
check(controller.Move(1)===0 && shown.length===5 && moves.length===2,'locked');
Main.osdWindowManager.show = (index,icon,label,level,max)=>shown.push([index,icon.to_string(),label,level,max]);
delete Main.osdWindowManager.showAll;
Main.sessionMode.isLocked=false;
controller.Show('brightness', 44);
check(shown.at(-1)[0]===-1 && shown.at(-1)[3]===0.44,'older shell');
print("GNOME JS checks passed", JSON.stringify(shown),JSON.stringify(moves));
"""
Path("tests/gnome/dials-test.js").write_text(s)
