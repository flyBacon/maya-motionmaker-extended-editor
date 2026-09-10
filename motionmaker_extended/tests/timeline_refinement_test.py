"""0.16.1 ownership boundaries, force cleanup and preview CRUD in real Maya."""
from timeline_fixture import *

passed=[]
def check(name):
    passed.append(name)
    print('PASS:',name,flush=True)
def state():
    return {c:tr.curve_snapshot(c) for c in all_curves}
def same(before):
    assert all(tr._equivalent(v,tr.curve_snapshot(c)) for c,v in before.items())
def undo():
    assert cmds.undoInfo(query=True,undoName=True)==tr.CHUNK
    cmds.undo();m.load()

# Explicit Pre/Post Guide keys are outside Guide ownership, even though they
# are inside the source Clip's reserved range. These are the actual false-refusal trigger.
for ch in rg.GUIDE_CHANNELS:
    for t in (61,120):
        value=cmds.getAttr(guide+'.'+ch,time=t) + (5 if ch=='translateX' and t==61 else 0)
        cmds.setKeyframe(guide,attribute=ch,time=t,value=value,inTangentType='linear',outTangentType='linear')
base=state()
base_ranges=tr.capture_layout(m).original
base_signatures={r.record_id:rg.curve_signature(guide,r.start_frame,r.end_frame) for r in m.records}
gap_before=cmds.getAttr(guide+'.translateX',time=70)
plan=tr.capture_layout(m);plan.move([ids[1]],915)
tr.relocate_clips(m,plan)
assert not tr._equivalent(gap_before,cmds.getAttr(guide+'.translateX',time=70))
assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in m.records)
for key in (ids[0],ids[2]):
    r=m.get(key);assert rg.curve_signature(guide,r.start_frame,r.end_frame)==base_signatures[key]
undo();same(base)
cmds.redo();m.load();assert m.get(ids[1]).start_frame==1000
undo();same(base)
check('far-right Linear B: unowned Pre/Post gap changes allowed; A/C Ready, UUIDs, Undo/Redo preserved')

# Force cleanup on source pelvis and Path, with full snapshot restoration.
for node,ch in ((joints[0],'translateX'),(p,'translateY')):
    cmds.setKeyframe(node,attribute=ch,time=1005,value=123,inTangentType='linear',outTangentType='linear')
leftovers=state()
pre=tr.preflight(m,plan)
assert sum(len(v) for v in pre.conflicts.values())==2
try: tr.relocate_clips(m,plan)
except tr.ForceableConflict as exc: assert exc.category=='forceable_conflict' and '2 unmanaged' in str(exc)
else: raise AssertionError('ordinary Apply accepted unmanaged keys')
same(leftovers)
tr.relocate_clips(m,plan,force=True)
assert all(1005 not in (cmds.keyframe(c,query=True,timeChange=True) or []) for c in pre.conflicts)
assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in m.records)
undo();same(leftovers)
check('Force removes only two unowned target keys; single Undo restores their complete snapshots')
for stage in ('staging','metadata'):
    def fail(phase):
        if phase==stage: raise RuntimeError('injected cleanup failure')
    try: tr.relocate_clips(m,plan,force=True,failure_hook=fail)
    except RuntimeError as exc: assert 'injected cleanup failure' in str(exc)
    else: raise AssertionError('failure injection did not run')
    same(leftovers);assert tr.capture_layout(m).original==base_ranges
check('Force failure rolls back both deletion and relocation')
for node,ch in ((joints[0],'translateX'),(p,'translateY')):
    cmds.cutKey(node,attribute=ch,time=(1005,1005),clear=True)

# Rename identity, range and strict exporter status, without animation changes.
plan=tr.capture_layout(m);plan.rename(ids[1],'B renamed')
assert m.get(ids[1]).name=='B'
before=state();tr.relocate_clips(m,plan)
r=m.get(ids[1]);assert (r.record_id,r.generator_uuid,r.action_style_uuid,r.start_frame,r.end_frame)==(ids[1],records[1].generator_uuid,records[1].action_style_uuid,85,96)
assert ge.sync_status(m,r)=='Out of Sync';same(before)
undo();assert m.get(ids[1]).name=='B';same(before)
check('preview Rename commits only name; UUID/ranges/content unchanged; exporter Out of Sync')

# Add/delete proposal only; first-fit and duration supplied through existing service.
plan=tr.capture_layout(m)
new=tr.propose_add(m,plan,g,37)
assert new.end-new.start+1==37 and new.record_id not in {r.record_id for r in m.records}
plan.rename(new.record_id,'Fresh')
tr.relocate_clips(m,plan)
assert m.get(new.record_id).name=='Fresh'
undo();assert len(m.records)==3
plan=tr.capture_layout(m);new=tr.propose_add(m,plan,g,37);plan.delete([new.record_id])
assert not plan.dirty
check('Add Duration first-fit; stable proposed ID; Add/Delete cancellation is a no-op')

plan=tr.capture_layout(m);plan.delete([ids[1]])
before=state();old_mapping=deepcopy(m.exporter_mappings)
tr.relocate_clips(m,plan)
assert ids[1] not in {r.record_id for r in m.records}
assert ids[1] not in rg.metadata_for(guide)['segments']
assert m.exporter_mappings==old_mapping
assert any(e['record_id']==ids[1] for e in rm._prepared_entries(root))
undo();same(before)
check('Delete follows existing policy: Guide removed, source/canonical retained, exporter tombstone kept; Undo restores')

# Delete the last managed segments, including a Guide whose curves become empty.
for ch in rg.GUIDE_CHANNELS:
    for t in (61,120):
        cmds.cutKey(guide,attribute=ch,time=(t,t),clear=True)
before=state()
plan=tr.capture_layout(m);plan.delete(ids)
tr.relocate_clips(m,plan)
assert not m.records and not rg.metadata_for(guide)['segments']
undo();same(before)
check('batch Delete all Clips including empty Guide curves is undoable')

# Force does not bypass managed conflicts, lock state, or corrupt metadata.
plan=tr.capture_layout(m);plan.move([ids[1]],-1)
try: tr.relocate_clips(m,plan,force=True)
except tr.RelocationError as exc: assert exc.category=='hard_error'
else: raise AssertionError('managed overlap forced')
plan=tr.capture_layout(m);plan.move([ids[1]],915)
cmds.setAttr(p+'.translateX',lock=True)
try: tr.relocate_clips(m,plan,force=True)
except tr.RelocationError as exc: assert exc.category=='hard_error' and 'Locked' in str(exc)
else: raise AssertionError('lock forced')
cmds.setAttr(p+'.translateX',lock=False)
raw=cmds.getAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR)
cmds.setAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR,'broken',type='string')
try: tr.relocate_clips(m,plan,force=True)
except tr.RelocationError as exc: assert exc.category=='hard_error' and 'metadata' in str(exc)
else: raise AssertionError('corrupt metadata forced')
cmds.setAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR,raw,type='string')
check('Force cannot bypass managed overlap, locked channels or corrupt metadata')

# A real referenced animCurve on a relevant Path channel is never forceable.
import tempfile, os
reference_file=os.path.join(tempfile.mkdtemp(prefix='mme_reference_curve_'),'curve.ma')
external=cmds.createNode('animCurveTU',name='externalTiming')
cmds.setKeyframe(external,time=1,value=1)
cmds.select(external,replace=True)
cmds.file(reference_file,force=True,exportSelected=True,type='mayaAscii')
cmds.delete(external)
loaded=cmds.file(reference_file,reference=True,namespace='external_test',returnNewNodes=True)
external=next(n for n in loaded if cmds.nodeType(n)=='animCurveTU')
reference_node=cmds.referenceQuery(external,referenceNode=True)
cmds.addAttr(p,longName='referencedTiming',attributeType='double',keyable=True)
cmds.connectAttr(external+'.output',p+'.referencedTiming')
try: tr.relocate_clips(m,plan,force=True)
except tr.RelocationError as exc: assert exc.category=='hard_error' and 'Referenced/locked' in str(exc)
else: raise AssertionError('referenced animation forced')
cmds.file(removeReference=True,referenceNode=reference_node)
cmds.deleteAttr(p+'.referencedTiming')
check('real referenced Path animation remains hard with Force')

# Owned interpolation drift is a normal warning, requiring no Force.
cmds.keyTangent(guide,edit=True,inTangentType='auto',outTangentType='auto')
before=state()
result=tr.relocate_clips(m,plan)
assert result.interpolation_diagnostics
for d in result.interpolation_diagnostics:
    assert d['classification'].startswith(('moved owned range','stationary Clip owned range'))
    assert d['error']>0 and d['channel'] and d['old_neighbours'] and d['final_neighbours']
undo();same(before)
check('owned auto-tangent drift warns with precise diagnostics; Apply and Undo succeed without Force')

# Test transaction-infrastructure failure only in this disposable standalone scene.
def destroy_undo(phase):
    if phase=='staging':
        cmds.flushUndo()
        raise RuntimeError('injected lost undo infrastructure')
try: tr.relocate_clips(m,plan,force=True,failure_hook=destroy_undo)
except tr.RelocationError as exc: assert exc.category=='hard_error' and 'Rollback' in str(exc)
else: raise AssertionError('lost rollback infrastructure accepted')
check('rollback infrastructure failure is hard and never force-overridden')
# First Clip in a metadata-free scene remains preview-only until Apply.
cmds.file(new=True,force=True)
character=cmds.motionMaker(addCharacter='adsk_canine',namespace='empty_layout',characterVersion=1)[0]
generator=cmds.motionMaker(character,addGenerator=True)[0]
cmds.motionMaker(generator,addPathLocator=True)
cmds.motionMaker(generator,addActionStyle='basic_wolf')
empty=cm.ClipManager();assert not empty.metadata_node
plan=tr.capture_layout(empty)
new=tr.propose_add(empty,plan,generator,37)
assert not cm.ClipManager().metadata_node
tr.relocate_clips(empty,plan)
node=empty.metadata_node
assert empty.get(new.record_id).end_frame-new.start+1==37
cmds.undo();empty.load()
assert not empty.records and not cmds.objExists(node)
check('first Add in metadata-free scene: preview, Apply, and one Undo restore empty state')
print(f'TIMELINE REFINEMENT: {len(passed)} scenarios passed',flush=True)
cmds.quit(force=True)
