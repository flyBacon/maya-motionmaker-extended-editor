"""Real Maya shared curves, canonical rigs, action events and transaction regression."""
import os
import sys
from copy import deepcopy
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as ai
from motionmaker_extended import (clip_manager as cm, root_guide as rg, root_motion as rm,
    generator_management as gm, timeline_relocation as tr, game_exporter as ge,
    character_export as ce)

cmds.loadPlugin('motionMaker',quiet=True)
cmds.loadPlugin('gameFbxExporter',quiet=True)
cmds.file(new=True,force=True)
cmds.currentUnit(time='film')
c=cmds.motionMaker(addCharacter='adsk_canine',namespace='relocation',characterVersion=1)[0]
g=cmds.motionMaker(c,addGenerator=True)[0]
cmds.motionMaker(g,addPathLocator=True)
a=cmds.motionMaker(g,addActionStyle='basic_wolf')[0]
v=gm.ensure_generator_visualization(g)[0]
p=cm.path_for_generator(g)
m=cm.ClipManager()
records=[m.add(n,g,a,s,s+11) for n,s in [('A',25),('B',85),('C',145)]]
ids=[r.record_id for r in records]
joints=rm.character_joints(c)
for node in joints+[p,v]:
    for channel in tr.TR:
        value=cmds.getAttr(node+'.'+channel)
        for r in records:
            for t in (r.start_frame-24,r.start_frame,r.end_frame,r.end_frame+24):
                cmds.setKeyframe(node,attribute=channel,time=t,value=value+t*0.001,
                                inTangentType='linear',outTangentType='linear')
# Non-keyable, already animated authoring channels must be included too.
cmds.addAttr(p,longName='authoredTiming',attributeType='double',keyable=True)
for r in records:
    for t in (r.start_frame-24,r.start_frame,r.end_frame,r.end_frame+24):
        cmds.setKeyframe(p,attribute='authoredTiming',time=t,value=r.start_frame,
                        inTangentType='linear',outTangentType='linear')
cmds.setAttr(p+'.authoredTiming',keyable=False)
interface=ai.NodeInterface(a)
interface.removeTimeRanges([i for i,_,_ in cm.action_style_time_ranges(a)])
for i,r in enumerate(records): interface.setTimeRange(r.start_frame,r.end_frame,i)
group=interface.getActionGroupIndex('movement')
tags=interface.getActionTagNames(group)
interface.setKeyList(group,[ai.ActionKey(t,tag) for r in records for t,tag in
                           [(r.start_frame,tags.index('jump')),(r.end_frame,tags.index('default'))]])
for r in records:
    asset=rg.create_or_update(r,m.resolve(r),v,
        [rg.GuideSample(t,(t*.1,0,t*.2),t*.01) for t in range(int(r.start_frame),int(r.end_frame)+1)],{})
    guide=asset.node
cmds.keyTangent(guide,edit=True,inTangentType='linear',outTangentType='linear')
# Refresh extraction baseline after authoring explicit tangents, and real Jump intent.
from motionmaker_extended import jump_root
payload=rg.metadata_for(guide)
for r in records:
    segment=payload['segments'][r.record_id]
    segment['extracted_signature']=rg.curve_signature(guide,r.start_frame,r.end_frame)
    timing=m.timing(r)
    segment['jump_intent']=[list(x) for x in jump_root.jump_intent_fingerprint(a,timing.reserved_start,timing.reserved_end)]
rg._set_metadata(guide,payload)
for r in records:
    baked=rm.bake_root_motion(m,r)
    assert baked.validation.passed
root=baked.export_root
exported=list(rm._export_joint_map_by_relative_key(root).values())
assert len(exported)==56
# Canonical interpolation is explicitly linear in this fidelity fixture.
cmds.keyTangent([root]+exported,edit=True,inTangentType='linear',outTangentType='linear')
assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in records)

# Weighted fixed tangent, locks, breakdowns and infinity on a shared Path curve.
curve=cmds.listConnections(p+'.translateX',source=True,destination=False,type='animCurve')[0]
cmds.keyTangent(curve,edit=True,weightedTangents=True)
cmds.keyTangent(curve,edit=True,inTangentType='fixed',outTangentType='fixed',
                inAngle=0.5,outAngle=0.5,inWeight=0.75,outWeight=0.75)
cmds.keyframe(curve,edit=True,time=(85,85),breakdown=True)
cmds.setInfinity(curve,preInfinite='cycle',postInfinite='linear')
preset=cmds.createNode('gameFbxExporter',name='timelineExport',skipSelect=True)
cmds.setAttr(preset+'.exportTypeIndex',2)
cmds.setAttr(preset+'.isTheLastOneSelected',True)
cmds.setAttr(preset+'.animClips[0].animClipName','Manual',type='string')
cmds.setAttr(preset+'.animClips[0].animClipStart',800)
cmds.setAttr(preset+'.animClips[0].animClipEnd',900)
model=cmds.createNode('gameFbxExporter',name='timelineModel',skipSelect=True)
cmds.setAttr(model+'.exportTypeIndex',1)
ge.sync_clip(m,records[1])
assert ge.sync_status(m,records[1])=='Synced'

nodes=joints+[p,v,guide,root]+exported
all_curves=sorted({curve for node in nodes for curve in cmds.listConnections(node,source=True,destination=False,type='animCurve') or []})
raw_metadata={m.metadata_node+'.'+cm.DATA_ATTR:cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR),
              guide+'.'+rg.GUIDE_METADATA_ATTR:cmds.getAttr(guide+'.'+rg.GUIDE_METADATA_ATTR),
              root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR:cmds.getAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR)}
original={curve:tr.curve_snapshot(curve) for curve in all_curves}
uuids={n:cm.node_uuid(n) for n in nodes}
old_signatures={r.record_id:rg.curve_signature(guide,r.start_frame,r.end_frame) for r in records}
def world_matrix(n,t):
    return tuple(cmds.getAttr(n+'.worldMatrix[0]',time=t))
old_matrices={n:[world_matrix(n,t) for t in (85,90,96)] for n in [root]+exported}
