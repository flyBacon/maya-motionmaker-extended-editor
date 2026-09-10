from timeline_fixture import *

completed=[]
def passed(name):
    completed.append(name)
    print('PASS:',name,flush=True)
def restored():
    m.load()
    assert tr.capture_layout(m).original==baseline.original
    assert all(tr._equivalent(original[c],tr.curve_snapshot(c)) for c in all_curves)
    assert all(cmds.getAttr(p)==v for p,v in raw_metadata.items())
def undo():
    assert cmds.undoInfo(query=True,undoName=True)==tr.CHUNK
    cmds.undo()
    restored()
def proposal():
    return tr.capture_layout(m)
baseline=proposal()

plan=proposal();plan.move([ids[1]],180)
queue=cmds.undoInfo(query=True,undoName=True)
pre=tr.preflight(m,plan)
assert cmds.undoInfo(query=True,undoName=True)==queue
assert any(r.kind=='Canonical bake' for r in pre.ranges)
assert any(r.curve==cmds.listConnections(p+'.authoredTiming',type='animCurve')[0] for r in pre.ranges)
restored()
passed('read-only preflight and all keyed Path channels')
tr.relocate_clips(m,plan)
assert all(cm.node_uuid(n)==u for n,u in uuids.items())
for key in (ids[0],ids[2]):
    r=m.get(key)
    assert rg.curve_signature(guide,r.start_frame,r.end_frame)==old_signatures[key]
assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in m.records)
for n,matrices in old_matrices.items():
    assert all(tr._equivalent(mat,world_matrix(n,t+180)) for mat,t in zip(matrices,(85,90,96)))
assert ge.sync_status(m,m.get(ids[1]))=='Out of Sync'
assert cmds.getAttr(preset+'.animClips[0].animClipStart')==800
assert (1,265.0,276.0) in cm.action_style_time_ranges(a)
assert sorted(k.time for k in interface.getKeyList(group))==[25,36,145,156,265,276]
passed('B relocation: source/Path/Visualization/Guide/canonical 56-joint world pose and Ready')
passed('owned Action windows + Jump tags shifted; unmanaged exporter untouched')
undo();passed('single native Undo restores entire Apply')
cmds.redo();assert m.get(ids[1]).start_frame==85 # Python cache reload is explicit for service callers.
m.load();assert m.get(ids[1]).start_frame==265
cmds.undo();restored();passed('native Redo and reload')

for moves,name in [([(ids[0],60),(ids[1],-60)],'A/B swap'),
                   ([(ids[0],120),(ids[1],-60),(ids[2],-60)],'arbitrary three-way reorder')]:
    plan=proposal()
    for key,delta in moves: plan.move([key],delta)
    tr.relocate_clips(m,plan)
    assert all(cm.node_uuid(n)==u for n,u in uuids.items())
    assert all(rm.preparation_state(m,r).state==rm.PREP_READY for r in m.records)
    undo();passed(name)

for stage in ('staging','keys','metadata'):
    plan=proposal();plan.move([ids[1]],180)
    def fail(current):
        if current==stage: raise RuntimeError('injected '+stage)
    try: tr.relocate_clips(m,plan,failure_hook=fail)
    except RuntimeError as exc: assert 'injected' in str(exc)
    else: raise AssertionError('missing injected failure')
    restored();passed('rollback after '+stage)

plan=proposal();plan.move([ids[1]],180)
cmds.setKeyframe(p,attribute='translateY',time=270,value=99)
try: tr.relocate_clips(m,plan)
except tr.ForceableConflict as exc: assert 'destination keys' in str(exc)
else: raise AssertionError('unmanaged collision was accepted')
cmds.undo();restored();passed('unmanaged destination refusal')

plan=proposal();plan.move([ids[1]],-1)
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'reserved ranges overlap' in str(exc)
else: raise AssertionError('reserved collision accepted')
restored();passed('reserved collision refusal')

plan=proposal();plan.move([ids[1]],180)
cmds.currentUnit(time='ntsc')
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'FPS changed' in str(exc)
else: raise AssertionError('FPS change accepted')
cmds.undo();restored();passed('stale proposal/FPS rejection')

# Read-only safety failures must leave the complete scene intact.
plan=proposal();plan.move([ids[1]],180)
cmds.setAttr(m.metadata_node+'.'+cm.DATA_ATTR,lock=True)
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'locked time metadata' in str(exc)
else: raise AssertionError('locked metadata accepted')
cmds.undo();restored();passed('locked metadata rejected before first write')
cmds.undoInfo(stateWithoutFlush=False)
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'Enable Maya Undo' in str(exc)
else: raise AssertionError('Undo-disabled Apply accepted')
finally: cmds.undoInfo(stateWithoutFlush=True)
restored();passed('disabled Undo rejected without flushing queue')
orphan=rg.metadata_for(guide)
orphan['segments']['deleted_clip']={'record_id':'deleted_clip','start':265,'end':276}
rg._set_metadata(guide,orphan)
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'Stored segment ownership overlap' in str(exc)
else: raise AssertionError('orphan stored range accepted')
cmds.undo();restored();passed('orphan metadata reserves destination even without keys')

cmds.setAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR,'{invalid',type='string')
try: tr.preflight(m,plan)
except tr.RelocationError as exc: assert 'Invalid canonical prepared metadata' in str(exc)
else: raise AssertionError('malformed prepared metadata silently ignored')
cmds.undo();restored();passed('malformed canonical metadata rejected without partial relocation')

# Explicit artist modifications must stay Modified; stale Bake must not be promoted.
cmds.keyframe(guide,attribute='translateY',edit=True,time=(90,90),relative=True,valueChange=2)
assert rg.is_artist_modified(guide,m.get(ids[1]))
assert rm.preparation_state(m,m.get(ids[1])).state==rm.PREP_STALE
plan=proposal();plan.move([ids[1]],180)
tr.relocate_clips(m,plan)
assert rg.is_artist_modified(guide,m.get(ids[1]))
assert rm.preparation_state(m,m.get(ids[1])).state==rm.PREP_STALE
cmds.undo();m.load();cmds.undo();restored();passed('Modified/Stale are preserved without false Ready')

# An ambiguous global Active Window is reported and never trimmed or extended.
interface.setTimeRange(1,1000,7)
plan=proposal();plan.move([ids[1]],180)
assert any('ambiguous/shared range' in x for x in tr.preflight(m,plan).warnings)
tr.relocate_clips(m,plan)
assert (7,1.0,1000.0) in cm.action_style_time_ranges(a)
cmds.undo();m.load()
interface.removeTimeRanges([7]);passed('ambiguous Action Window warning, no destructive guess')

# Native auto recalculation reports drift, but key snapshots stay strict.
cmds.keyTangent(guide,edit=True,inTangentType='auto',outTangentType='auto')
auto_before={c:tr.curve_snapshot(c) for c in all_curves}
plan=proposal();plan.move([ids[0]],60);plan.move([ids[1]],-60)
result=tr.relocate_clips(m,plan)
assert result.interpolation_diagnostics
assert any('Managed key values are preserved' in w for w in result.warnings)
cmds.undo();m.load()
assert all(tr._equivalent(auto_before[c],tr.curve_snapshot(c)) for c in all_curves)
passed('automatic tangent warning, successful Apply and Undo')
# Persistence is checked after the Undo tests, in a disposable scene file.
cmds.keyTangent(guide,edit=True,inTangentType='linear',outTangentType='linear')
plan=proposal();plan.move([ids[1]],180)
tr.relocate_clips(m,plan)
saved={c:tr.curve_snapshot(c) for c in all_curves}
saved_layout=tr.capture_layout(m).original
saved_meta=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
import tempfile
with tempfile.TemporaryDirectory(prefix='mme_timeline_') as folder:
    scene=os.path.join(folder,'relocation.ma')
    cmds.file(rename=scene)
    cmds.file(save=True,type='mayaAscii',force=True)
    cmds.file(scene,open=True,force=True)
    m=cm.ClipManager()
    assert tr.capture_layout(m).original==saved_layout
    assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==saved_meta
    def persisted_semantics(snapshot):
        snapshot=deepcopy(snapshot)
        if not any(snapshot['weighted']):
            # Maya ASCII omits dormant endpoint weights on non-weighted curves;
            # those weights cannot affect evaluation and are not persisted data.
            for key in snapshot['keys']:
                key[3].pop('inWeight',None)
                key[3].pop('outWeight',None)
        return snapshot
    assert all(tr._equivalent(persisted_semantics(saved[c]),
                              persisted_semantics(tr.curve_snapshot(c))) for c in all_curves)
passed('save/reopen preserves UUIDs, animation and relocated metadata')
print(f'TIMELINE RELOCATION: {len(completed)} scenarios passed',flush=True)
cmds.quit(force=True)
