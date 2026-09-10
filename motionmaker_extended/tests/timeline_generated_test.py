"""Native MotionMaker generated ranges and independent Character isolation."""
import sys,os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as gi
from motionmaker_extended import clip_manager as cm, root_motion as rm, timeline_relocation as tr
cmds.loadPlugin('motionMaker',quiet=True)
cmds.currentUnit(time='film')
m=cm.ClipManager()
def character(namespace):
    c=cmds.motionMaker(addCharacter='adsk_canine',namespace=namespace,characterVersion=1)[0]
    g=cmds.motionMaker(c,addGenerator=True)[0]
    cmds.motionMaker(g,addPathLocator=True)
    a=cmds.motionMaker(g,addActionStyle='basic_wolf')[0]
    cmds.motionMaker(g,avs=True)
    return c,g,a,cm.path_for_generator(g)
c,g,a,p=character('native_layout')
rs=[m.add(n,g,a,s,s+11) for n,s in [('A',25),('B',85),('C',145)]]
for r in rs:
    timing=m.timing(r)
    for t in (timing.reserved_start,timing.reserved_end):
        cmds.setKeyframe(p,attribute='translateZ',time=t,value=t*2,
                        inTangentType='linear',outTangentType='linear')
    m.generate_selection(r,timing.reserved_start,timing.reserved_end)
nodes=rm.character_joints(c)+[p,cm._generator_visualization(g)]
# Explicit tangent authoring before snapshot; relocation itself must not change types.
cmds.keyTangent(nodes,edit=True,inTangentType='linear',outTangentType='linear')
other,og,oa,op=character('independent_layout')
other_record=m.add('Other Character',og,oa,85,96)
other_joint=rm.character_joints(other)[0]
cmds.setKeyframe(other_joint,attribute='translateX',time=85,value=50)
cmds.setKeyframe(other_joint,attribute='translateX',time=96,value=100)
curves=sorted({curve for node in nodes+[other_joint] for curve in cmds.listConnections(node,source=True,destination=False,type='animCurve') or []})
snap={curve:tr.curve_snapshot(curve) for curve in curves}
plan=tr.capture_layout(m)
plan.move([rs[1].record_id],180)
tr.relocate_clips(m,plan)
for curve in cmds.listConnections(other_joint,source=True,destination=False,type='animCurve') or []:
    assert tr._equivalent(tr.curve_snapshot(curve),snap[curve])
assert cmds.undoInfo(query=True,undoName=True)==tr.CHUNK
cmds.undo();m.load()
assert all(tr._equivalent(tr.curve_snapshot(c),snap[c]) for c in curves)
print('PASS native Generate Selection context/source/Visualization/Path relocation and independent Character isolation',flush=True)
# Different Characters may overlap, but a shared Path cannot own two overlapping ranges.
gi.NodeInterface(og).setPathControl(p)
plan=tr.capture_layout(m);plan.move([rs[1].record_id],180)
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'ownership overlaps' in str(exc)
else: raise AssertionError('ambiguous shared Path ownership accepted')
print('PASS overlapping shared Path ownership refused across Characters',flush=True)
cmds.quit(force=True)
