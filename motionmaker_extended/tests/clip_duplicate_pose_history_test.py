"""Duplicate reuses explicit-anchor Smart Copy/Paste for Pre-to-Start poses."""

import os
import sys
import math

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtWidgets

app = QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

from motionmaker_extended import authoring_batch, clip_duplicate, clip_manager, pose_keys
from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.timeline_relocation import _curves, _equivalent, curve_snapshot


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="ntsc")
character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="duplicate_pose_history",
    characterVersion=1,
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
manager = clip_manager.ClipManager()
source_a = manager.add("Source A", generator, action, 31, 40)   # Pre 1
source_b = manager.add("Source B", generator, action, 101, 110)  # Pre 71
# Occupy the intervening timeline so first-fit destinations are far from both
# sources, while retaining the same Character-level reserved policy.
manager.add("Long Blocker", generator, action, 171, 970)         # reserved 141..1000

plugs = pose_keys.character_joint_plugs(character)
probe_plug = next(
    plug for plug in plugs
    if plug.endswith(".rotateX") and "c_root" not in plug
)
for frame in range(1, 32):
    cmds.setKeyframe(probe_plug, time=frame, value=100.0 + frame)
for frame in range(71, 102):
    cmds.setKeyframe(probe_plug, time=frame, value=1000.0 + frame)


def normalized_pose(clip):
    timing = manager.timing(clip)
    result = {}
    for plug in plugs:
        times = cmds.keyframe(
            plug,
            query=True,
            time=(timing.reserved_start, clip.start_frame),
            timeChange=True,
        ) or []
        values = cmds.keyframe(
            plug,
            query=True,
            time=(timing.reserved_start, clip.start_frame),
            valueChange=True,
        ) or []
        if times:
            result[plug] = tuple(
                (float(time) - timing.reserved_start, float(value))
                for time, value in zip(times, values)
            )
    return result


def probe_values(clip):
    timing = manager.timing(clip)
    values = cmds.keyframe(
        probe_plug,
        query=True,
        time=(timing.reserved_start, clip.start_frame),
        valueChange=True,
    ) or []
    return tuple(float(value) for value in values)


def pose_equivalent(left, right):
    if left.keys() != right.keys():
        return False
    for plug in left:
        if len(left[plug]) != len(right[plug]):
            return False
        for (left_time, left_value), (right_time, right_value) in zip(
            left[plug], right[plug]
        ):
            if left_time != right_time or not math.isclose(
                left_value, right_value, abs_tol=1.0e-5, rel_tol=1.0e-9
            ):
                return False
    return True


# Establish a direct manual Smart Copy/Smart Paste result at exactly the range
# Duplicate's allocator will use, then remove it without changing the sources.
target_range = manager.next_available_range(generator, length=10)
manual = manager.add("Manual Baseline", generator, action, *target_range)
cmds.currentTime(777)
copy_result = pose_keys.copy_poses(
    manager, source_a, current_time=source_a.start_frame
)
assert (
    copy_result.source_start,
    copy_result.source_end,
    copy_result.frame_count,
) == (1.0, 31.0, 31)
pose_keys.smart_paste(
    manager,
    manual,
    pose_keys.PLACEMENT_ALL_ON_PATH,
    current_time=manual.start_frame,
)
assert cmds.currentTime(query=True) == 777.0
manual_pose = normalized_pose(manual)
assert len(manual_pose[probe_plug]) == 31
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Paste Clip Poses"
cmds.undo()
manager.delete(manual.record_id)
manager.load()
assert manager.next_available_range(generator, length=10) == target_range

# Duplicate is byte-for-byte equivalent at the stored pose-key level to the
# shared Clipboard services and remains one Undo item.
joint_curves = sorted({curve for plug in plugs for curve in (
    cmds.listConnections(plug, source=True, destination=False, type="animCurve") or []
)})
before = {curve: curve_snapshot(curve) for curve in joint_curves}
record_count = len(manager.records)
cmds.flushUndo()
duplicate_a = clip_duplicate.duplicate_clip(manager, source_a.record_id)
assert (duplicate_a.start_frame, duplicate_a.end_frame) == target_range
duplicate_pose = normalized_pose(duplicate_a)
assert pose_equivalent(duplicate_pose, manual_pose)
assert len(probe_values(duplicate_a)) == 31
assert cmds.currentTime(query=True) == 777.0
assert cmds.undoInfo(query=True, undoName=True) == clip_duplicate.CHUNK
cmds.undo()
manager.load()
assert len(manager.records) == record_count
assert all(
    _equivalent(snapshot, curve_snapshot(curve))
    for curve, snapshot in before.items()
)
cmds.redo()
manager.load()
assert len(probe_values(manager.get(duplicate_a.record_id))) == 31
cmds.undo()
manager.load()

# Batch planning remains separate, while each authoritative Duplicate service
# performs source_i copy immediately followed by duplicate_i paste.


class Planner:
    pass


planner = Planner()
planner.manager = manager
sources = [source_a, source_b]
plans = ClipManagerWidget._plan_batch_duplicates(planner, sources)
plans_by_id = {
    source.record_id: (target, name) for source, target, name in plans
}
before_batch = {curve: curve_snapshot(curve) for curve in joint_curves}
events = []
real_copy = pose_keys.copy_poses
real_paste = pose_keys.smart_paste


def logging_copy(active_manager, record, *args, **kwargs):
    events.append(("copy", record.record_id))
    return real_copy(active_manager, record, *args, **kwargs)


def logging_paste(active_manager, record, *args, **kwargs):
    events.append(("paste", record.record_id))
    return real_paste(active_manager, record, *args, **kwargs)


pose_keys.copy_poses = logging_copy
pose_keys.smart_paste = logging_paste
cmds.flushUndo()
try:
    created = authoring_batch.run_records(
        manager,
        "MotionMaker Extended Duplicate Clips",
        [source.record_id for source in sources],
        lambda source: clip_duplicate.duplicate_clip(
            manager,
            source.record_id,
            target_range=plans_by_id[source.record_id][0],
            target_name=plans_by_id[source.record_id][1],
        ),
    )
finally:
    pose_keys.copy_poses = real_copy
    pose_keys.smart_paste = real_paste
assert len(created) == 2
assert len(probe_values(created[0])) == len(probe_values(created[1])) == 31
assert events == [
    ("copy", source_a.record_id),
    ("paste", created[0].record_id),
    ("copy", source_b.record_id),
    ("paste", created[1].record_id),
]
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Duplicate Clips"
cmds.undo()
manager.load()
assert len(manager.records) == record_count
assert all(
    _equivalent(snapshot, curve_snapshot(curve))
    for curve, snapshot in before_batch.items()
)
cmds.redo()
manager.load()
assert all(len(probe_values(manager.get(record.record_id))) == 31 for record in created)
cmds.undo()
manager.load()

# A failure after the second source's native paste is still owned by the outer
# batch transaction: records, pre-existing curves and newly created curves all
# return to their pre-batch state.
rollback_plans = ClipManagerWidget._plan_batch_duplicates(planner, sources)
rollback_by_id = {
    source.record_id: (target, name) for source, target, name in rollback_plans
}
rollback_metadata = cmds.getAttr(
    manager.metadata_node + "." + clip_manager.DATA_ATTR
)
rollback_curve_ids = set(cmds.ls(type="animCurve", uuid=True) or [])
rollback_probe = curve_snapshot(
    (cmds.listConnections(
        probe_plug, source=True, destination=False, type="animCurve"
    ) or [])[0]
)


def fail_second_created(_record):
    raise RuntimeError("injected post-paste Duplicate failure")


cmds.flushUndo()
try:
    authoring_batch.run_records(
        manager,
        "MotionMaker Extended Duplicate Clips",
        [source.record_id for source in sources],
        lambda source: clip_duplicate.duplicate_clip(
            manager,
            source.record_id,
            target_range=rollback_by_id[source.record_id][0],
            target_name=rollback_by_id[source.record_id][1],
            on_created=(
                fail_second_created
                if source.record_id == source_b.record_id
                else None
            ),
        ),
    )
except RuntimeError as exc:
    assert "post-paste Duplicate failure" in str(exc)
else:
    raise AssertionError("Expected post-paste batch Duplicate failure")
manager.load()
assert len(manager.records) == record_count
assert cmds.getAttr(
    manager.metadata_node + "." + clip_manager.DATA_ATTR
) == rollback_metadata
assert set(cmds.ls(type="animCurve", uuid=True) or []) == rollback_curve_ids
assert _equivalent(
    rollback_probe,
    curve_snapshot(
        (cmds.listConnections(
            probe_plug, source=True, destination=False, type="animCurve"
        ) or [])[0]
    ),
)

print(
    "PASS 30fps C+1 manual Smart Copy/Paste parity, far destination, "
    "batch source isolation, one Undo/Redo and post-paste rollback",
    flush=True,
)
cmds.quit(force=True)
