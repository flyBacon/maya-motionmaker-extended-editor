"""Per-Clip optional clean-root rebase is rigid, persistent and fingerprinted."""

import math
import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()
import maya.api.OpenMaya as om
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, game_exporter, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="clip_rebase", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = cmds.motionMaker(generator, avs=True)[0]

for frame, values in (
    (10, (100.0, 12.0, 220.0, 35.0)),
    (11, (108.0, 14.0, 228.0, 55.0)),
    (12, (119.0, 17.0, 235.0, 82.0)),
):
    for attr, value in zip(
        ("translateX", "translateY", "translateZ", "rotateY"), values
    ):
        cmds.setKeyframe(visualization, attribute=attr, time=frame, value=value)

manager = clip_manager.ClipManager()
record = manager.add("Moving Rebase", generator, action, 10, 12)
assert manager.rebase_start_root(record) is False
raw = root_motion.prepare_clip(manager, record)
assert raw.validation.passed and raw.rebase_start_root is False
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY

raw_world = {}
for frame in (10, 11, 12):
    cmds.currentTime(frame)
    raw_world[frame] = {
        "root": om.MMatrix(cmds.xform(raw.export_root, q=True, ws=True, matrix=True)),
        "joints": {
            source: om.MMatrix(cmds.xform(export, q=True, ws=True, matrix=True))
            for source, export in raw.joint_map
        },
    }

manager.set_rebase_start_root(record, True)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_STALE
sync_before = game_exporter.sync_status(manager, record)
rebased = root_motion.prepare_clip(manager, record)
assert rebased.validation.passed and rebased.rebase_start_root is True
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
assert game_exporter.sync_status(manager, record) == sync_before
inverse_start = raw_world[10]["root"].inverse()


def matrix_error(a, b):
    return max(abs(float(left) - float(right)) for left, right in zip(list(a), list(b)))


for frame in (10, 11, 12):
    cmds.currentTime(frame)
    actual_root = om.MMatrix(cmds.xform(rebased.export_root, q=True, ws=True, matrix=True))
    expected_root = raw_world[frame]["root"] * inverse_start
    assert matrix_error(actual_root, expected_root) < 1.0e-4
    if frame == 10:
        assert matrix_error(actual_root, om.MMatrix()) < 1.0e-4
    for source, export in rebased.joint_map:
        actual = om.MMatrix(cmds.xform(export, q=True, ws=True, matrix=True))
        expected = raw_world[frame]["joints"][source] * inverse_start
        assert matrix_error(actual, expected) < 2.0e-3
        raw_relative = raw_world[frame]["joints"][source] * raw_world[frame]["root"].inverse()
        rebased_relative = actual * actual_root.inverse()
        assert matrix_error(raw_relative, rebased_relative) < 2.0e-3

# Turn-in-place fixture: constant clean-root translation disappears while yaw
# remains the same relative 0 -> 90-degree rotation.
pivot = root_motion.RootPivot(0.0, 0.0, (0, 0, 0), (0, 0, 0), (0, 0, 1))
samples = [
    root_motion.RootSample(1.0, (33.0, 4.0, 12.0), 20.0),
    root_motion.RootSample(2.0, (33.0, 4.0, 12.0), 110.0),
]
anchor_inverse = root_motion._root_sample_matrix(samples[0]).inverse()
localized = [root_motion._transform_root_sample(item, anchor_inverse) for item in samples]
assert max(abs(value) for value in localized[0].translate) < 1.0e-8
assert abs(localized[0].yaw_degrees) < 1.0e-8
assert math.hypot(localized[1].translate[0], localized[1].translate[2]) < 1.0e-8
assert abs(localized[1].translate[1]) < 1.0e-8
assert abs(localized[1].yaw_degrees - 90.0) < 1.0e-8

# Per-Clip option survives scene serialization; legacy/default stays false.
with tempfile.TemporaryDirectory(prefix="mme_clip_rebase_") as directory:
    scene = os.path.join(directory, "rebase.ma")
    cmds.file(rename=scene)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene, open=True, force=True)
    loaded = clip_manager.ClipManager()
    assert loaded.rebase_start_root(record.record_id) is True
    loaded.set_rebase_start_root(record.record_id, False)
    assert loaded.rebase_start_root(record.record_id) is False

print("MOTIONMAKER_EXTENDED_CLIP_ROOT_REBASE_OK")
