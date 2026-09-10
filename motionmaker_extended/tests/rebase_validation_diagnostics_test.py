"""Sharp-yaw Rebase diagnostics identify the exact failing joint/frame/stage."""

import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="rebase_diagnostics", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = cmds.motionMaker(generator, avs=True)[0]

for frame, yaw in zip(range(10, 15), (150.0, 175.0, -175.0, -130.0, -70.0)):
    for channel, value in (
        ("translateX", 80.0 + (frame - 10) * 0.3),
        ("translateY", 4.0),
        ("translateZ", 160.0 + (frame - 10) * 0.2),
        ("rotateY", yaw),
    ):
        cmds.setKeyframe(visualization, attribute=channel, time=frame, value=value)

manager = clip_manager.ClipManager()
record = manager.add("Sharp Reorientation", generator, action, 10, 14)
manager.set_rebase_start_root(record, True)
result = root_motion.prepare_clip(manager, record)
assert result.validation.passed
stage_names = [name for name, _metrics in result.validation_stages]
assert stage_names[:4] == [
    "joint_solve",
    "after_keying",
    "before_euler_filter",
    "after_euler_filter",
]
for _name, metrics in result.validation_stages:
    assert metrics.max_pose_translation_error <= root_motion.TRANSLATION_TOLERANCE
    assert (
        metrics.max_pose_orientation_error_degrees
        <= root_motion.ORIENTATION_TOLERANCE_DEGREES
    )

# Deliberately perturb one leaf channel at one frame.  The full validator must
# retain exact source/export matrices, quaternions, joint and frame.
source, export = result.joint_map[-1]
cmds.keyframe(
    export,
    attribute="translateX",
    time=(12, 12),
    relative=True,
    valueChange=0.053,
)
rebase_inverse = root_motion._clip_start_rebase_inverse(
    result.visualization, result.pivot, result.start_frame
)
metrics = root_motion.validate_prepared_hierarchy(
    result.export_root,
    dict(result.joint_map),
    result.visualization,
    result.pivot,
    root_motion.sample_times(result.start_frame, result.end_frame),
    world_rebase_inverse=rebase_inverse,
)
assert not metrics.passed
assert metrics.translation_detail is not None
assert metrics.translation_detail.joint == cmds.ls(source, long=True)[0]
assert metrics.translation_detail.frame == 12.0
assert len(metrics.translation_detail.source_world_matrix) == 16
assert len(metrics.translation_detail.export_world_matrix) == 16
assert len(metrics.translation_detail.source_quaternion) == 4
assert len(metrics.translation_detail.export_quaternion) == 4
message = root_motion._validation_failure_message(metrics)
assert "frame=12" in message and metrics.translation_detail.joint in message

print("REBASE_STAGE_MAXIMA")
for name, stage in result.validation_stages:
    print(
        name,
        stage.max_pose_translation_error,
        stage.max_pose_orientation_error_degrees,
        stage.translation_detail.joint if stage.translation_detail else "-",
        stage.translation_detail.frame if stage.translation_detail else "-",
    )
print("MOTIONMAKER_EXTENDED_REBASE_VALIDATION_DIAGNOSTICS_OK")
