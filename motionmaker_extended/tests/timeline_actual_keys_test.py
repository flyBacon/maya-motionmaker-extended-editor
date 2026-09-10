"""Fresh native Generate/Extract/Bake: empty context is not curve content."""
import os, sys
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
from motionmaker_extended import clip_manager as cm, root_motion as rm, root_guide as rg, timeline_relocation as tr
cmds.loadPlugin('motionMaker',quiet=True)
cmds.file(new=True,force=True)
cmds.currentUnit(time='film')
# Stable native authoring defaults for the success case; no existing curve edits.
# Default auto curves can truly change between their actual endpoint keys.
cmds.keyTangent(g=True,inTangentType='linear',outTangentType='linear')
c=cmds.motionMaker(addCharacter='adsk_canine',namespace='actual_keys',characterVersion=1)[0]
g=cmds.motionMaker(c,addGenerator=True)[0]
cmds.motionMaker(g,addPathLocator=True)
a=cmds.motionMaker(g,addActionStyle='basic_wolf')[0]
cmds.motionMaker(g,avs=True)
p=cm.path_for_generator(g)
m=cm.ClipManager()
records=[m.add(n,g,a,s,s+23) for n,s in [('A',25),('B',97)]]
for r in records:
    for t in (r.start_frame,r.end_frame):
        cmds.setKeyframe(p,attribute='translateZ',time=t,value=t*2,inTangentType='linear',outTangentType='linear')
    m.generate(r)
for r in records:
    rm.extract_root_motion(m,r)
    # Match the reported scene: Step Guide, untouched native generated joints.
    guide=rg.guide_for_character(c,migrate=False)
    cmds.keyTangent(guide,edit=True,outTangentType='step')
    assert rm.bake_root_motion(m,r).validation.passed
joints=rm.character_joints(c)
head=next(j for j in joints if j.split('|')[-1].split(':')[-1]=='c_head_01')
curve=cmds.listConnections(head+'.rotateX',source=True,destination=False,type='animCurve')[0]
assert min(cmds.keyframe(curve,query=True,timeChange=True))==25
plan=tr.capture_layout(m);plan.move([records[0].record_id],324)
# Zero owned keys: evaluation varies, but this channel has no Clip content.
cmds.addAttr(p,longName='unownedOnly',attributeType='double',keyable=True)
for t,v in ((200,1),(600,9)):
    cmds.setKeyframe(p,attribute='unownedOnly',time=t,value=v,inTangentType='linear',outTangentType='linear')
pre=tr.preflight(m,plan)
curves=sorted({r.curve for r in pre.ownership})
before={x:tr.curve_snapshot(x) for x in curves}
pre_value=cmds.keyframe(curve,query=True,eval=True,time=(1,1))[0]
guide=rg.guide_for_character(c,migrate=False)
root=rm.find_character_export_roots(c)[0]
identities={n:cm.node_uuid(n) for n in [guide,root]+list(rm._export_joint_map_by_relative_key(root).values())}
tr.relocate_clips(m,plan)
# Values/metadata on all source, Path, Guide and canonical curves are exact snapshots,
# with only key time changed within A's owned range.
for x, snapshot in before.items():
    actual=tr.curve_snapshot(x)
    expected=dict(snapshot)
    expected['keys']=[]
    owners=[r for r in pre.ranges if r.curve==x]
    for key in snapshot['keys']:
        owner=next((r for r in owners if r.start<=key[0]<=r.end),None)
        expected['keys'].append((key[0]+(owner.delta if owner else 0),*key[1:]))
    expected['keys'].sort(key=lambda k:k[0])
    assert tr._equivalent(expected,actual),x
assert all(cm.node_uuid(n)==u for n,u in identities.items())
assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in m.records)
post_value=cmds.keyframe(curve,query=True,eval=True,time=(325,325))[0]
assert not tr._equivalent(pre_value,post_value),(pre_value,post_value)
print('PASS fresh two Clips Generate(output-only), Extract/Bake, far move; empty Pre evaluation changed',pre_value,post_value,flush=True)
assert cmds.undoInfo(query=True,undoName=True)==tr.CHUNK
cmds.undo();m.load()
assert all(tr._equivalent(s,tr.curve_snapshot(x)) for x,s in before.items())
cmds.redo();m.load();assert m.get(records[0].record_id).start_frame==349
cmds.undo();m.load()
print('PASS all actual owned key times/values/tangents, Guide/canonical UUID/Ready and single Undo/Redo',flush=True)
# Auto drift is reported, including between actual owned keys; not a hard failure.
cmds.keyTangent(curve,edit=True,inTangentType='auto',outTangentType='auto')
cmds.cutKey(curve,time=(26,46),clear=True)
cmds.keyframe(curve,edit=True,time=(48,48),valueChange=20)
base=tr.curve_snapshot(curve)
plan=tr.capture_layout(m);plan.move([records[0].record_id],324)
result=tr.relocate_clips(m,plan)
assert result.interpolation_diagnostics
cmds.undo();m.load()
assert tr._equivalent(base,tr.curve_snapshot(curve))
print('PASS interpolation between actual keys warns; successful Apply and Undo',flush=True)
cmds.quit(force=True)
