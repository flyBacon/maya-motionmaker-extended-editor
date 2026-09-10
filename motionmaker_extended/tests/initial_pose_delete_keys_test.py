"""Initial Pose persistence and scoped Delete Clip Keys regression."""

import math
import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, pose_keys


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
cmds.playbackOptions(minTime=1, maxTime=300)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="initial_pose_test", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
path = cmds.motionMaker(generator, addPathLocator=True)[0]
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
manager = clip_manager.ClipManager()
record = manager.add("Initial Pose Clip", generator, action, 25, 124)

# Fresh Character Initial Pose is captured before any generated/author keys.
plugs = pose_keys.character_joint_plugs(character)
fresh_values = {plug: float(cmds.getAttr(plug)) for plug in plugs}
snapshot_node = pose_keys.ensure_initial_pose_snapshot(character)
assert snapshot_node and cmds.objExists(snapshot_node)
assert pose_keys.ensure_initial_pose_snapshot(character) == snapshot_node
assert pose_keys.initial_pose_source(character) == "fresh Character Initial Pose snapshot"

# Record the observed fresh-vs-bind relationship without making bindPose the
# Initial Pose contract.  Standard canine has a small but real difference.
matrix_error = 0.0
for joint in cmds.motionMaker(character, info="joint_nodes") or []:
    bind = cmds.getAttr(joint + ".bindPose")
    if bind and len(bind) == 1 and isinstance(bind[0], (list, tuple)):
        bind = bind[0]
    world = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    matrix_error = max(
        matrix_error,
        max(abs(float(first) - float(second)) for first, second in zip(world, bind)),
    )
assert math.isfinite(matrix_error)

test_plug = next(plug for plug in plugs if plug.endswith(".translateX"))
fresh_value = fresh_values[test_plug]
cmds.setKeyframe(test_plug, time=50, value=fresh_value + 25.0)
cmds.currentTime(50)
cmds.playbackOptions(minTime=10, maxTime=200)
cmds.select(path, replace=True)
selection_before = cmds.ls(selection=True, uuid=True)
source = pose_keys.paste_initial_pose(manager, record)
assert source == "fresh Character snapshot"
assert abs(cmds.getAttr(test_plug) - fresh_value) <= 1.0e-8
assert cmds.currentTime(query=True) == 50
assert cmds.playbackOptions(query=True, minTime=True) == 10
assert cmds.playbackOptions(query=True, maxTime=True) == 200
assert cmds.ls(selection=True, uuid=True) == selection_before
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Paste Initial Pose"
cmds.undo()
assert abs(cmds.getAttr(test_plug) - (fresh_value + 25.0)) <= 1.0e-8

# Build generated-joint keys around and inside the full Clip context [1, 148].
for frame, value in ((0, 0.0), (1, 10.0), (50, 500.0), (148, 1480.0), (149, 1490.0)):
    cmds.setKeyframe(test_plug, time=frame, value=value)
for attribute in ("translateX", "orientation"):
    for frame, value in ((0, 1.0), (50, 5.0), (149, 9.0)):
        cmds.setKeyframe(path, attribute=attribute, time=frame, value=value)

record_count = len(manager.records)
cmds.currentTime(77)
cmds.playbackOptions(minTime=700, maxTime=800)
cmds.select(path, replace=True)
selection_before = cmds.ls(selection=True, uuid=True)
path_translate_before = cmds.keyframe(
    path + ".translateX", query=True, timeChange=True
) or []
path_orientation_before = cmds.keyframe(
    path + ".orientation", query=True, timeChange=True
) or []

result = pose_keys.delete_clip_keys(manager, record)
assert (result.start, result.end) == (1.0, 148.0)
assert result.removed_key_count >= 3
assert cmds.keyframe(test_plug, query=True, timeChange=True) == [0.0, 149.0]
assert cmds.keyframe(path + ".translateX", query=True, timeChange=True) == path_translate_before
assert cmds.keyframe(path + ".orientation", query=True, timeChange=True) == path_orientation_before
assert len(manager.records) == record_count
assert cmds.currentTime(query=True) == 77
assert cmds.playbackOptions(query=True, minTime=True) == 700
assert cmds.playbackOptions(query=True, maxTime=True) == 800
assert cmds.ls(selection=True, uuid=True) == selection_before
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Delete Clip Keys"

# One undo restores Character keys and leaves Path/Clip state unchanged.
cmds.undo()
assert cmds.keyframe(test_plug, query=True, timeChange=True) == [
    0.0,
    1.0,
    50.0,
    148.0,
    149.0,
]
assert cmds.keyframe(path + ".translateX", query=True, timeChange=True) == path_translate_before
assert cmds.keyframe(path + ".orientation", query=True, timeChange=True) == path_orientation_before
assert len(manager.records) == record_count

# Once animation exists, initialization is non-destructive and never replaces
# the original snapshot with the current timeline pose.
assert pose_keys.ensure_initial_pose_snapshot(character) == snapshot_node

# The snapshot is Character-level scene metadata, not ephemeral Clip/clipboard
# data, and therefore survives a normal scene save/reopen.
with tempfile.TemporaryDirectory(prefix="mme_initial_pose_") as directory:
    scene_path = os.path.join(directory, "initial_pose_scene.ma")
    cmds.file(rename=scene_path)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene_path, open=True, force=True)
    reopened_character = (cmds.ls(type="momaCharacter", long=True) or [""])[0]
    reopened_manager = clip_manager.ClipManager()
    assert reopened_character
    assert len(reopened_manager.records) == 1
    assert (
        pose_keys.initial_pose_source(reopened_character)
        == "fresh Character Initial Pose snapshot"
    )

print(
    "MOTIONMAKER_EXTENDED_INITIAL_POSE_DELETE_KEYS_TEST_PASSED",
    "fresh_bind_matrix_error=",
    matrix_error,
)
