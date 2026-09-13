"""Real Maya Path-only copy, shared ownership, rollback and one Undo/Redo."""
from PySide6 import QtWidgets
app = QtWidgets.QApplication([])
from timeline_fixture import *
from motionmaker_extended.clip_duplicate import duplicate_clip, CHUNK
from motionmaker_extended import pose_keys

# Transform/shape channels, including non-keyable animation and outside keys.
shape = (cmds.listRelatives(p, shapes=True, fullPath=True) or [])[0]
cmds.addAttr(shape, longName='duplicateTestChannel', attributeType='double')
for t in (60, 85, 96, 120, 121):
    cmds.setKeyframe(shape, attribute='duplicateTestChannel', time=t, value=t*.2,
                    inTangentType='linear', outTangentType='linear')
cmds.addAttr(shape, longName='autoTestChannel', attributeType='double')
for t,value in ((61,0),(85,9),(96,3),(120,12)):
    cmds.setKeyframe(shape, attribute='autoTestChannel', time=t, value=value,
                    inTangentType='auto', outTangentType='auto')
source = m.get(ids[1]); source_data = deepcopy(vars(source))
expected_range = m.next_available_range(g, length=12)
path_curves = tr._curves(p) | tr._curves(shape)
before_path = {c: tr.curve_snapshot(c) for c in path_curves}
joint_curves = {curve for joint in joints for curve in tr._curves(joint)}
before_joints = {curve: tr.curve_snapshot(curve) for curve in joint_curves}
protected = {
    c: tr.curve_snapshot(c)
    for c in all_curves if c not in path_curves and c not in joint_curves
}
metadata = {plug: cmds.getAttr(plug) for plug in raw_metadata}
node_ids = set(cmds.ls(uuid=True))
cmds.undoInfo(state=True); cmds.flushUndo()
new = duplicate_clip(m, source.record_id)
assert new.record_id != source.record_id and new.name == 'B_Copy'
assert (new.start_frame,new.end_frame) == expected_range
assert new.generator_uuid == source.generator_uuid and new.action_style_uuid == source.action_style_uuid
assert vars(m.get(source.record_id)) == source_data
assert new.record_id not in m.exporter_mappings and new.record_id not in m.clip_export_options
assert new.record_id not in rg.metadata_for(guide)['segments']
assert all(e.get('record_id') != new.record_id for e in rm._prepared_entries(root))
assert rm.preparation_state(m,new).state != rm.PREP_READY
assert set(cmds.ls(uuid=True)) == node_ids
for curve, before in before_path.items():
    expected = deepcopy(before)
    expected['keys'] += [(k[0]+new.start_frame-source.start_frame,*k[1:])
                         for k in before['keys'] if 61 <= k[0] <= 120]
    expected['keys'].sort(key=lambda k:k[0])
    assert tr._equivalent(tr.curve_snapshot(curve),expected),curve
assert all(tr._equivalent(tr.curve_snapshot(c),s) for c,s in protected.items())
history = m.timing(new)
assert history.reserved_start == new.start_frame - cm.context_frames()
assert any(
    cmds.keyframe(
        plug,
        query=True,
        time=(history.reserved_start, new.start_frame),
        keyframeCount=True,
    ) == int(cm.context_frames()) + 1
    for plug in pose_keys.character_joint_plugs(c)
)
assert all(cmds.getAttr(plug)==value for plug,value in metadata.items() if plug != m.metadata_node+'.'+cm.DATA_ATTR)
assert cmds.undoInfo(query=True,undoName=True)==CHUNK
cmds.undo(); m.load()
assert len(m.records)==3
assert all(cmds.getAttr(plug)==value for plug,value in metadata.items())
assert all(tr._equivalent(tr.curve_snapshot(c),s) for c,s in before_path.items())
assert all(tr._equivalent(tr.curve_snapshot(c),s) for c,s in before_joints.items())
cmds.redo(); m.load(); assert m.get(new.record_id).name=='B_Copy'
cmds.undo(); m.load()

# No Force UI: even one unowned destination key causes refusal without writes.
cmds.setKeyframe(p,attribute='translateY',time=expected_range[0],value=123)
token=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
try: duplicate_clip(m,source.record_id)
except cm.ClipManagerError as exc: assert 'destination' in str(exc)
else: raise AssertionError('Expected destination refusal')
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==token
cmds.undo(); m.load()
# Inject failure after both keys and record have been created.
def fail(record): raise RuntimeError('injected copy failure')
cmds.flushUndo()
try: duplicate_clip(m,source.record_id,on_created=fail)
except RuntimeError as exc: assert 'injected' in str(exc)
else: raise AssertionError('Expected rollback')
assert len(m.records)==3
assert all(cmds.getAttr(plug)==value for plug,value in metadata.items())
assert all(tr._equivalent(tr.curve_snapshot(c),s) for c,s in before_path.items())
# Undo disabled must refuse before creating a record.
cmds.undoInfo(stateWithoutFlush=False)
try: duplicate_clip(m,source.record_id)
except cm.ClipManagerError as exc: assert 'Undo' in str(exc)
else: raise AssertionError('Expected Undo refusal')
cmds.undoInfo(stateWithoutFlush=True)
print('PASS Path transform/shape keys, metadata, outside ranges, generated isolation, conflict, rollback, Undo/Redo',flush=True)

# Actual table Duplicate button and normal new-record focus are one logical Undo.
from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.editor import _EmbeddedMOMAWindow
stock=_EmbeddedMOMAWindow(parent=None); widget=ClipManagerWidget(stock)
widget.refresh(); widget._restore_selection(source.record_id); app.processEvents()
assert widget.duplicate_button.text()=='Duplicate Clip' and widget.delete_button.text()=='Delete Clip'
cmds.flushUndo(); widget.duplicate_button.click()
assert len(widget.manager.records)==4
assert widget.selected_record().name=='B_Copy'
assert cmds.undoInfo(query=True,undoName=True)==CHUNK
cmds.undo(); widget.manager.load(); assert len(widget.manager.records)==3
assert all(tr._equivalent(tr.curve_snapshot(c),s) for c,s in before_path.items())
widget.shutdown(); stock.close()
# No authored Path keys in the source range means no invented boundary keys.
for curve in path_curves:
    cmds.cutKey(curve, time=(61,120), clear=True)
m.load()
empty_before={c:tr.curve_snapshot(c) for c in path_curves if cmds.objExists(c)}
empty_curve_ids=set(cmds.ls(type="animCurve",uuid=True))
new=duplicate_clip(m,source.record_id)
assert all(tr._equivalent(tr.curve_snapshot(c),v) for c,v in empty_before.items())
assert set(cmds.ls(type='animCurve',uuid=True))==empty_curve_ids
second=duplicate_clip(m,source.record_id)
assert second.name=='B_Copy2' and second.record_id!=new.record_id
print('PASS empty Path source adds no keys; unique copy names',flush=True)
# Same Path on another Character still has managed target ownership even when empty.
c2=cmds.motionMaker(addCharacter='adsk_canine',namespace='duplicate_other',characterVersion=1)[0]
g2=cmds.motionMaker(c2,addGenerator=True)[0]
a2=cmds.motionMaker(g2,addActionStyle='basic_wolf')[0]
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as gi
gi.NodeInterface(g2).setPathControl(p)
lo,hi=m.next_available_range(g,length=12)
other=m.add('Other Character',g2,a2,lo,hi)
token=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
try: duplicate_clip(m,source.record_id)
except cm.ClipManagerError as exc: assert 'Shared Path managed range' in str(exc)
else: raise AssertionError('Expected shared Path ownership refusal')
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==token
print('PASS Duplicate button, new selection, one UI Undo and cross-Character shared Path protection',flush=True)
cmds.quit(force=True)
