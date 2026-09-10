"""Exploratory native tangent probe; no production boundary edits."""
import json
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
cmds.currentUnit(time='film')
results=[]
for mode in ('none','outward_step','outward_linear_step','guards','fixed_boundary_sides'):
    c=cmds.createNode('animCurveTU',name='probe_'+mode)
    for t,v in ((0,-3),(25,1),(35,5),(48,2),(100,12)):
        cmds.setKeyframe(c,time=t,value=v,inTangentType='auto',outTangentType='auto')
    samples=[25+i*.25 for i in range(93)]
    def values(offset=0):
        return [cmds.keyframe(c,query=True,eval=True,time=(t+offset,t+offset))[0] for t in samples]
    before=values()
    def tangent(t,**kwargs):cmds.keyTangent(c,edit=True,time=(t,t),**kwargs)
    try:
        if mode=='outward_step':
            tangent(25,lock=False,inTangentType='step')
            tangent(48,lock=False,outTangentType='step')
        elif mode=='outward_linear_step':
            tangent(25,lock=False,inTangentType='linear')
            tangent(48,lock=False,outTangentType='step')
        elif mode=='guards':
            for t in (24,49):
                value=cmds.keyframe(c,query=True,eval=True,time=(t,t))[0]
                cmds.setKeyframe(c,time=t,value=value,insert=True)
        elif mode=='fixed_boundary_sides':
            for t in (25,48):
                ia=cmds.keyTangent(c,query=True,time=(t,t),inAngle=True)[0]
                oa=cmds.keyTangent(c,query=True,time=(t,t),outAngle=True)[0]
                tangent(t,lock=False,inTangentType='fixed',outTangentType='fixed',inAngle=ia,outAngle=oa)
            tangent(48,outTangentType='step')
        isolated=values()
        lo,hi=(24,49) if mode=='guards' else (25,48)
        cmds.keyframe(c,edit=True,time=(lo,hi),relative=True,timeChange=10000,option='over')
        cmds.keyframe(c,edit=True,time=(lo+10000,hi+10000),relative=True,timeChange=-9700,option='over')
        after=values(300)
        results.append(dict(mode=mode,isolation_error=max(abs(a-b) for a,b in zip(before,isolated)),final_error=max(abs(a-b) for a,b in zip(before,after)),first_in=cmds.keyTangent(c,query=True,time=(325,325),inTangentType=True),last_out=cmds.keyTangent(c,query=True,time=(348,348),outTangentType=True)))
    except RuntimeError as e:results.append(dict(mode=mode,error=str(e)))
print('BOUNDARY_PROBE '+json.dumps(results),flush=True)
cmds.quit(force=True)
