"""Duplicate freezes only Auto sides that native paste changes on managed neighbours."""

import os
import sys
from copy import deepcopy

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import authoring_batch
from motionmaker_extended import clip_duplicate as duplicate
from motionmaker_extended import clip_manager as cm
from motionmaker_extended import timeline_relocation as tr


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")


def tangent_state(curve, time):
    fields = (
        "inTangentType",
        "outTangentType",
        "inAngle",
        "outAngle",
        "inWeight",
        "outWeight",
        "lock",
        "weightLock",
    )
    return {
        field: (cmds.keyTangent(
            curve, query=True, time=(time, time), **{field: True}
        ) or [None])[0]
        for field in fields
    }


def evaluated(curve, start, end):
    times = [start + index * 0.25 for index in range(int((end - start) * 4) + 1)]
    return tuple(
        float((cmds.keyframe(curve, query=True, eval=True, time=(time, time)) or [0.0])[0])
        for time in times
    )


def max_error(first, second):
    return max(abs(old - new) for old, new in zip(first, second))


def add_channel(path, name, first_value, weighted, previous_type="auto"):
    cmds.addAttr(path, longName=name, attributeType="double", keyable=True)
    for time, value in (
        (1, first_value),
        (50, 0.0),
        (100, 10.0),
        (148, 20.0),
        (220, -150.0),
        (296, -100.0),
    ):
        cmds.setKeyframe(
            path,
            attribute=name,
            time=time,
            value=value,
            inTangentType="linear",
            outTangentType="linear",
        )
    curve = cmds.listConnections(
        path + "." + name,
        source=True,
        destination=False,
        type="animCurve",
    )[0]
    cmds.keyTangent(curve, edit=True, weightedTangents=weighted)
    cmds.keyTangent(curve, edit=True, time=(148, 148), outTangentType="step")
    cmds.keyTangent(
        curve,
        edit=True,
        time=(296, 296),
        inTangentType=previous_type,
        outTangentType="step",
        lock=True,
    )
    return curve


character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="boundary_preserve",
    characterVersion=1,
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
path = cm.path_for_generator(generator)
manager = cm.ClipManager()
source = manager.add("BoundarySource", generator, action, 25, 124)
blocker = manager.add("BoundaryBlocker", generator, action, 173, 272)
assert manager.next_available_range(generator, 100) == (321.0, 420.0)

weighted_change = add_channel(
    path, "weightedBoundaryChange", -70.0, weighted=True
)
weighted_extremum = add_channel(
    path, "weightedBoundaryExtremum", -183.5, weighted=True
)
weighted_fixed = add_channel(
    path, "weightedBoundaryFixed", -70.0, weighted=True, previous_type="fixed"
)
unweighted_change = add_channel(
    path, "unweightedBoundaryChange", -70.0, weighted=False
)
curves = (
    weighted_change,
    weighted_extremum,
    weighted_fixed,
    unweighted_change,
)
before = {curve: tr.curve_snapshot(curve) for curve in curves}
states = {curve: tangent_state(curve, 296.0) for curve in curves}
samples = {curve: evaluated(curve, 220.0, 296.0) for curve in curves}

# Pose history uses its already-covered authoritative service; isolate this
# test to Path topology and the enclosing Duplicate transaction.
real_copy_poses = duplicate.pose_keys.copy_poses
real_smart_paste = duplicate.pose_keys.smart_paste
duplicate.pose_keys.copy_poses = lambda *_args, **_kwargs: None
duplicate.pose_keys.smart_paste = lambda *_args, **_kwargs: None

cmds.undoInfo(state=True)
cmds.flushUndo()
created = duplicate.duplicate_clip(manager, source.record_id)
assert (created.start_frame, created.end_frame) == (321.0, 420.0)

for curve in (weighted_change, unweighted_change):
    after = tangent_state(curve, 296.0)
    assert states[curve]["inTangentType"] == "auto"
    assert after["inTangentType"] == "fixed"
    assert after["outTangentType"] == "step"
    assert after["lock"] == states[curve]["lock"] is True
    assert after["weightLock"] == states[curve]["weightLock"]
    assert max_error(samples[curve], evaluated(curve, 220.0, 296.0)) < 1.0e-9

assert tangent_state(weighted_extremum, 296.0) == states[weighted_extremum]
assert tangent_state(weighted_fixed, 296.0) == states[weighted_fixed]
assert cmds.undoInfo(query=True, undoName=True) == duplicate.CHUNK
cmds.undo()
manager.load()
assert len(manager.records) == 2
assert all(tr._equivalent(before[curve], tr.curve_snapshot(curve)) for curve in curves)
cmds.redo()
manager.load()
assert manager.get(created.record_id).name == "BoundarySource_Copy"
assert tangent_state(weighted_change, 296.0)["inTangentType"] == "fixed"
assert tangent_state(unweighted_change, 296.0)["inTangentType"] == "fixed"
assert tangent_state(weighted_extremum, 296.0)["inTangentType"] == "auto"
cmds.undo()
manager.load()
assert all(tr._equivalent(before[curve], tr.curve_snapshot(curve)) for curve in curves)
print(
    "PASS weighted/unweighted left boundary preservation, local-extremum no-op, "
    "Fixed no-op, Step/lock state and one Undo/Redo",
    flush=True,
)

# A second Character leaves a first-fit gap before a later managed Clip. Native
# paste changes that future Clip's outgoing Auto side; protect it symmetrically.
right_character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="boundary_right",
    characterVersion=1,
)[0]
right_generator = cmds.motionMaker(right_character, addGenerator=True)[0]
cmds.motionMaker(right_generator, addPathLocator=True)
right_action = cmds.motionMaker(right_generator, addActionStyle="basic_wolf")[0]
right_path = cm.path_for_generator(right_generator)
right_source = manager.add(
    "RightSource", right_generator, right_action, 25, 34
)
manager.add("RightBlocker", right_generator, right_action, 200, 209)
assert manager.next_available_range(right_generator, 10) == (83.0, 92.0)
cmds.addAttr(
    right_path, longName="rightBoundaryChange", attributeType="double", keyable=True
)
for time, value in ((1, 0.0), (58, -300.0), (176, -100.0), (200, 0.0)):
    cmds.setKeyframe(
        right_path,
        attribute="rightBoundaryChange",
        time=time,
        value=value,
        inTangentType="linear",
        outTangentType="linear",
    )
right_curve = cmds.listConnections(
    right_path + ".rightBoundaryChange",
    source=True,
    destination=False,
    type="animCurve",
)[0]
cmds.keyTangent(right_curve, edit=True, weightedTangents=False)
cmds.keyTangent(
    right_curve,
    edit=True,
    time=(176, 176),
    inTangentType="fixed",
    outTangentType="auto",
    lock=False,
)
right_before = tr.curve_snapshot(right_curve)
right_state = tangent_state(right_curve, 176.0)
right_samples = evaluated(right_curve, 176.0, 200.0)
cmds.flushUndo()
right_created = duplicate.duplicate_clip(manager, right_source.record_id)
right_after = tangent_state(right_curve, 176.0)
assert right_after["outTangentType"] == "fixed"
assert right_after["inTangentType"] == right_state["inTangentType"]
assert right_after["lock"] == right_state["lock"]
assert right_after["weightLock"] == right_state["weightLock"]
assert max_error(right_samples, evaluated(right_curve, 176.0, 200.0)) < 1.0e-9
cmds.undo()
manager.load()
assert tr._equivalent(right_before, tr.curve_snapshot(right_curve))
cmds.redo()
manager.load()
assert manager.get(right_created.record_id).name == "RightSource_Copy"
assert tangent_state(right_curve, 176.0)["outTangentType"] == "fixed"
cmds.undo()
manager.load()
print("PASS symmetric right managed outgoing Auto preservation", flush=True)

# Batch remains a thin coordinator. First Duplicate needs preservation; second
# follows it at a boundary whose incoming side is already Linear.
first_range = manager.next_available_range(generator, 100)
planning = cm.ClipManager(auto_load=False)
planning.records = deepcopy(manager.records)
planning.records.append(
    cm.ClipRecord(
        "__planned_first__",
        "PlannedFirst",
        source.generator_uuid,
        source.action_style_uuid,
        first_range[0],
        first_range[1],
    )
)
second_range = planning.next_available_range(generator, 100)
plans = {
    source.record_id: (first_range, "BatchBoundarySource"),
    blocker.record_id: (second_range, "BatchBoundaryBlocker"),
}
batch_before = {curve: tr.curve_snapshot(curve) for curve in curves}
batch_record_count = len(manager.records)
cmds.flushUndo()
created_batch = authoring_batch.run_records(
    manager,
    "MotionMaker Extended Duplicate Clips",
    (source.record_id, blocker.record_id),
    lambda record: duplicate.duplicate_clip(
        manager,
        record.record_id,
        target_range=plans[record.record_id][0],
        target_name=plans[record.record_id][1],
    ),
)
assert len(created_batch) == 2
assert tangent_state(weighted_change, 296.0)["inTangentType"] == "fixed"
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Duplicate Clips"
cmds.undo()
manager.load()
assert len(manager.records) == batch_record_count
assert all(
    tr._equivalent(batch_before[curve], tr.curve_snapshot(curve))
    for curve in curves
)
cmds.redo()
manager.load()
assert all(manager.get(record.record_id) for record in created_batch)
assert tangent_state(weighted_change, 296.0)["inTangentType"] == "fixed"
cmds.undo()
manager.load()
duplicate.pose_keys.copy_poses = real_copy_poses
duplicate.pose_keys.smart_paste = real_smart_paste
print("PASS mixed boundary-preservation batch and one Undo/Redo", flush=True)

cmds.quit(force=True)
