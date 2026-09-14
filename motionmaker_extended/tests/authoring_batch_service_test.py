"""Real Maya multi-Clip authoring batches, allocation, rollback and Undo/Redo."""

from PySide6 import QtWidgets

app = QtWidgets.QApplication([])

from timeline_fixture import *
from motionmaker_extended import authoring_batch as batch
from motionmaker_extended import clip_delete, clip_duplicate, path_authoring, pose_keys
from motionmaker_extended.clip_ui import ClipManagerWidget


selected = [records[0], records[1]]
selected_ids = [record.record_id for record in selected]


class Planner:
    manager = m


# Duplicate plans every destination before scene writes and reserves earlier
# planned results while allocating later ones.
plans = ClipManagerWidget._plan_batch_duplicates(Planner(), selected)
assert len(plans) == 2
planned_timings = [cm.clip_timing(*target) for _source, target, _name in plans]
assert planned_timings[0].reserved_end < planned_timings[1].reserved_start
path_before = {curve: tr.curve_snapshot(curve) for curve in tr._curves(p)}
metadata_before = cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR)
cmds.undoInfo(state=True)
cmds.flushUndo()
plans_by_id = {
    source.record_id: (target, name) for source, target, name in plans
}
created = batch.run_records(
    m,
    "MotionMaker Extended Duplicate Clips",
    selected_ids,
    lambda source: clip_duplicate.duplicate_clip(
        m,
        source.record_id,
        target_range=plans_by_id[source.record_id][0],
        target_name=plans_by_id[source.record_id][1],
    ),
)
assert len(created) == 2 and len({record.record_id for record in created}) == 2
assert [(record.start_frame, record.end_frame) for record in created] == [
    target for _source, target, _name in plans
]
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Duplicate Clips"
cmds.undo()
m.load()
assert len(m.records) == 3
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before
assert all(tr._equivalent(path_before[curve], tr.curve_snapshot(curve)) for curve in path_before)
cmds.redo()
m.load()
assert all(m.get(record.record_id) for record in created)
cmds.undo()
m.load()

# A conflict in the second planned destination rolls back the first duplicate,
# while preserving the pre-existing unmanaged destination key.
conflict_plans = ClipManagerWidget._plan_batch_duplicates(Planner(), selected)
conflict_time = cm.clip_timing(*conflict_plans[1][1]).reserved_start
cmds.setKeyframe(p, attribute="translateY", time=conflict_time, value=987.0)
conflict_before = {curve: tr.curve_snapshot(curve) for curve in tr._curves(p)}
metadata_before_conflict = cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR)
cmds.flushUndo()
try:
    conflict_by_id = {
        source.record_id: (target, name)
        for source, target, name in conflict_plans
    }
    batch.run_records(
        m,
        "MotionMaker Extended Duplicate Clips",
        selected_ids,
        lambda source: clip_duplicate.duplicate_clip(
            m,
            source.record_id,
            target_range=conflict_by_id[source.record_id][0],
            target_name=conflict_by_id[source.record_id][1],
        ),
    )
except Exception as exc:
    assert "destination" in str(exc).lower()
else:
    raise AssertionError("Expected second Duplicate destination conflict")
m.load()
assert len(m.records) == 3
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before_conflict
assert all(
    tr._equivalent(conflict_before[curve], tr.curve_snapshot(curve))
    for curve in conflict_before
)
cmds.cutKey(p + ".translateY", time=(conflict_time, conflict_time), clear=True)

# Two managed ranges mirror together and remain one Undo item.
mirror_before = {curve: tr.curve_snapshot(curve) for curve in tr._curves(p)}
cmds.flushUndo()
results = batch.run_records(
    m,
    "MotionMaker Extended Mirror Paths",
    selected_ids,
    lambda record: path_authoring.mirror_clip_path(m, record.record_id, "Z"),
)
assert len(results) == 2
mirrored = {curve: tr.curve_snapshot(curve) for curve in mirror_before}
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Mirror Paths"
cmds.undo()
assert all(tr._equivalent(mirror_before[curve], tr.curve_snapshot(curve)) for curve in mirror_before)
cmds.redo()
assert all(tr._equivalent(mirrored[curve], tr.curve_snapshot(curve)) for curve in mirrored)
cmds.undo()

# A genuinely invalid second Clip (its Generator lost its Path) rejects after
# the first mirror and the outer transaction restores that first range.
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

bad_generator = cmds.motionMaker(c, addGenerator=True)[0]
bad_path = cmds.motionMaker(bad_generator, addPathLocator=True)[0]
bad_action = cmds.motionMaker(bad_generator, addActionStyle="basic_wolf")[0]
bad_start, bad_end = m.next_available_range(bad_generator, length=12)
bad_record = m.add("Invalid Path Batch", bad_generator, bad_action, bad_start, bad_end)
generator_interface.NodeInterface(bad_generator).setPathControl(None)
cmds.flushUndo()
try:
    batch.run_records(
        m,
        "MotionMaker Extended Mirror Paths",
        [selected[0].record_id, bad_record.record_id],
        lambda record: path_authoring.mirror_clip_path(m, record.record_id, "Z"),
    )
except Exception as exc:
    assert "Path" in str(exc)
else:
    raise AssertionError("Expected atomic batch rollback")
assert all(tr._equivalent(mirror_before[curve], tr.curve_snapshot(curve)) for curve in mirror_before)
generator_interface.NodeInterface(bad_generator).setPathControl(bad_path)
m.delete(bad_record.record_id)

# Clear two reserved joint ranges in one item; Undo restores both.
joint_curves = sorted({curve for joint in joints for curve in tr._curves(joint)})
joints_before = {curve: tr.curve_snapshot(curve) for curve in joint_curves}
cmds.flushUndo()
batch.run_records(
    m,
    "MotionMaker Extended Clear Clip Keys Batch",
    selected_ids,
    lambda record: pose_keys.delete_clip_keys(m, record),
)
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Clear Clip Keys Batch"
cleared_joints = {curve: tr.curve_snapshot(curve) for curve in joint_curves}
cmds.undo()
assert all(tr._equivalent(joints_before[curve], tr.curve_snapshot(curve)) for curve in joint_curves)
cmds.redo()
assert all(tr._equivalent(cleared_joints[curve], tr.curve_snapshot(curve)) for curve in joint_curves)
cmds.undo()

cmds.flushUndo()
try:
    batch.run_records(
        m,
        "MotionMaker Extended Clear Clip Keys Batch",
        selected_ids,
        lambda record: (
            pose_keys.delete_clip_keys(m, record)
            if record.record_id == selected[0].record_id
            else (_ for _ in ()).throw(RuntimeError("injected Clear failure"))
        ),
    )
except RuntimeError as exc:
    assert "Clear failure" in str(exc)
else:
    raise AssertionError("Expected Clear batch rollback")
assert all(tr._equivalent(joints_before[curve], tr.curve_snapshot(curve)) for curve in joint_curves)

# Existing Extract/Bake services also nest into one batch Undo item. The Guide
# preflight is current for both selected Clips in this fixture.
for record in selected:
    for time in range(int(record.start_frame), int(record.end_frame) + 1):
        for channel in ("translateX", "translateY", "translateZ", "rotateY"):
            cmds.setKeyframe(
                v,
                attribute=channel,
                time=time,
                value=cmds.getAttr(v + "." + channel, time=time),
            )
guide_curves = sorted(tr._curves(guide))
guide_before_root_batch = {curve: tr.curve_snapshot(curve) for curve in guide_curves}
guide_metadata_before_root_batch = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)
cmds.flushUndo()
extracted = batch.run_records(
    m,
    "MotionMaker Extended Extract Root Motion Batch",
    selected_ids,
    lambda record: rm.extract_root_motion(m, record),
)
assert len(extracted) == 2
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Extract Root Motion Batch"
guide_after_extract = {curve: tr.curve_snapshot(curve) for curve in guide_curves}
guide_metadata_after_extract = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)
cmds.undo()
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_before_root_batch
assert all(
    tr._equivalent(guide_before_root_batch[curve], tr.curve_snapshot(curve))
    for curve in guide_curves
)
cmds.redo()
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_after_extract
assert all(
    tr._equivalent(guide_after_extract[curve], tr.curve_snapshot(curve))
    for curve in guide_curves
)
cmds.undo()

# A failure after the first real Extract restores the holistic Guide segment.
cmds.flushUndo()
try:
    batch.run_records(
        m,
        "MotionMaker Extended Extract Root Motion Batch",
        selected_ids,
        lambda record: (
            rm.extract_root_motion(m, record)
            if record.record_id == selected[0].record_id
            else (_ for _ in ()).throw(RuntimeError("injected Extract failure"))
        ),
    )
except RuntimeError as exc:
    assert "Extract failure" in str(exc)
else:
    raise AssertionError("Expected Extract batch rollback")
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_before_root_batch
assert all(
    tr._equivalent(guide_before_root_batch[curve], tr.curve_snapshot(curve))
    for curve in guide_curves
)

def canonical_snapshots():
    snapshots = {}
    for node in [root, *exported]:
        for curve in tr._curves(node):
            plugs = cmds.listConnections(
                curve + ".output", source=False, destination=True, plugs=True
            ) or []
            assert len(plugs) == 1
            snapshots[plugs[0]] = tr.curve_snapshot(curve)
    return snapshots


# Force real work here: an unchanged Ready batch is intentionally a validated
# no-op so repeated production clicks do not retain duplicate canonical curves.
for selected_record in selected:
    assert rm.mark_clip_stale(m, selected_record)
    rm.extract_root_motion(m, selected_record)
canonical_before = canonical_snapshots()
prepared_before = cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR)
cmds.flushUndo()
baked = batch.run_records(
    m,
    "MotionMaker Extended Bake Root Motion Batch",
    selected_ids,
    lambda record: rm.bake_root_motion(m, record),
)
assert len(baked) == 2 and all(result.validation.passed for result in baked)
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Bake Root Motion Batch"
canonical_after = canonical_snapshots()
prepared_after = cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR)
cmds.undo()
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == prepared_before
assert tr._equivalent(canonical_before, canonical_snapshots())
cmds.redo()
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == prepared_after
assert tr._equivalent(canonical_after, canonical_snapshots())
cmds.undo()

# A failure after the first real Bake restores canonical curves and metadata.
cmds.flushUndo()
try:
    batch.run_records(
        m,
        "MotionMaker Extended Bake Root Motion Batch",
        selected_ids,
        lambda record: (
            rm.bake_root_motion(m, record)
            if record.record_id == selected[0].record_id
            else (_ for _ in ()).throw(RuntimeError("injected Bake failure"))
        ),
    )
except RuntimeError as exc:
    assert "Bake failure" in str(exc)
else:
    raise AssertionError("Expected Bake batch rollback")
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == prepared_before
assert tr._equivalent(canonical_before, canonical_snapshots())

# Delete removes all selected records/Guide segments atomically and one Undo
# restores the complete metadata and holistic Guide data.
guide_before = {curve: tr.curve_snapshot(curve) for curve in tr._curves(guide)}
metadata_before = cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR)
guide_metadata_before = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)


def delete_one(record):
    return clip_delete.delete_clip(m, record)


# A failure after deleting the first record restores records and Guide data.
cmds.flushUndo()
try:
    batch.run_records(
        m,
        "MotionMaker Extended Delete Clips",
        selected_ids,
        lambda record: (
            delete_one(record)
            if record.record_id == selected[0].record_id
            else (_ for _ in ()).throw(RuntimeError("injected Delete failure"))
        ),
    )
except RuntimeError as exc:
    assert "Delete failure" in str(exc)
else:
    raise AssertionError("Expected Delete batch rollback")
m.load()
assert len(m.records) == 3
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_before
assert all(tr._equivalent(guide_before[curve], tr.curve_snapshot(curve)) for curve in guide_before)

cmds.flushUndo()
batch.run_records(
    m,
    "MotionMaker Extended Delete Clips",
    selected_ids,
    delete_one,
)
assert len(m.records) == 1
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Delete Clips"
cmds.undo()
m.load()
assert len(m.records) == 3
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_before
assert all(tr._equivalent(guide_before[curve], tr.curve_snapshot(curve)) for curve in guide_before)
cmds.redo()
m.load()
assert len(m.records) == 1
cmds.undo()
m.load()
assert len(m.records) == 3

print(
    "PASS planned batch Duplicate, destination/invalid-Path rollback, batch Mirror/Clear/Delete "
    "and batch Extract/Bake with one Undo/Redo",
    flush=True,
)
cmds.quit(force=True)
