"""Extract -> editable Guide -> Bake workflow and persistence regression."""

import os
import sys
import tempfile

import maya.standalone


maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import (
    character_export,
    clip_manager,
    export_organization,
    motion_trails,
    root_guide,
    root_motion,
)


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="root_guide_workflow", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
path = cmds.motionMaker(generator, addPathLocator=True)[0]
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = cmds.motionMaker(generator, avs=True)[0]
for frame, xyz in (
    (1, (0.0, 0.0, 0.0)),
    (45, (35.0, 8.0, 130.0)),
    (90, (95.0, 15.0, 230.0)),
):
    for axis, value in zip("XYZ", xyz):
        cmds.setKeyframe(path, attribute="translate" + axis, time=frame, value=value)

manager = clip_manager.ClipManager()
record = manager.add("Editable Ground", generator, action, 25, 48)
assert manager.generate(record) is not False

discovery = character_export.discover_character_skeleton(character)
pivot = root_motion.calculate_body_centered_pivot(
    character, list(discovery.generated_joints)
)
times = root_motion.sample_times(record.start_frame, record.end_frame)
automatic = root_motion.root_samples_from_matrices(
    times,
    [root_motion._world_matrix_at(visualization, time) for time in times],
    pivot,
)

# Extract owns Guide only; canonical Bake does not yet exist.
extracted = root_motion.extract_root_motion(manager, record)
assert extracted.root_policy == "ground"
assert root_guide.state(manager, record).state == root_guide.GUIDE_STATE_CURRENT
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_EXTRACTED
assert not root_motion.find_character_export_roots(character)
guide = extracted.guide
guide_uuid = cmds.ls(guide, uuid=True)[0]
for expected in automatic:
    cmds.currentTime(expected.time)
    actual = cmds.xform(guide, query=True, worldSpace=True, translation=True)
    assert max(abs(a - b) for a, b in zip(actual, expected.translate)) < 1.0e-8

# Independent Path/Root trails coexist; hiding either does not delete its graph.
path_trail = motion_trails.create_path_motion_trail(path, 1, 72)
root_trail = motion_trails.update_root_motion_trail(
    guide, record.start_frame, record.end_frame, visible=True
)
path_trail_uuid = cmds.ls(path_trail.node, uuid=True)[0]
root_trail_uuid = cmds.ls(root_trail.node, uuid=True)[0]
infrastructure = export_organization.find_extended_container(character)
assert infrastructure.rsplit("|", 1)[-1] == "MME_canine_Extended"
members = export_organization.container_nodes(infrastructure)
assert path_trail.node in members and path_trail.handle in members
assert root_trail.node in members and root_trail.handle in members
assert guide not in members and path not in members
motion_trails.set_extended_motion_trail_visibility(False)
motion_trails.set_root_motion_trail_visibility(False)
assert cmds.objExists(path_trail.node) and cmds.objExists(root_trail.node)

# Untouched Guide Bake is numerically the old Ground target.
baked = root_motion.bake_root_motion(manager, record)
assert baked.validation.passed
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
for expected in automatic:
    cmds.currentTime(expected.time)
    actual = cmds.xform(baked.export_root, query=True, worldSpace=True, translation=True)
    assert max(abs(a - b) for a, b in zip(actual, expected.translate)) <= 1.0e-8

# Manual Graph-Editor-equivalent key edit changes Guide truth and makes only
# canonical Bake stale. Source Character matrices remain untouched.
middle = 36.0
cmds.currentTime(middle)
source_before = {
    joint: tuple(cmds.xform(joint, query=True, worldSpace=True, matrix=True))
    for joint in discovery.production_joints
}
old_y = cmds.getAttr(guide + ".translateY", time=middle)
cmds.setKeyframe(guide, attribute="translateY", time=middle, value=old_y + 5.0)
guide_state = root_guide.state(manager, record)
assert guide_state.state == root_guide.GUIDE_STATE_CURRENT and guide_state.modified
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_STALE
try:
    root_motion.extract_root_motion(manager, record)
except root_guide.RootGuideOverwriteError:
    pass
else:
    raise AssertionError("Re-extract silently overwrote manually edited Guide curves")

manual_bake = root_motion.bake_root_motion(manager, record)
assert manual_bake.validation.passed
cmds.currentTime(middle)
root_y = cmds.xform(
    manual_bake.export_root, query=True, worldSpace=True, translation=True
)[1]
assert abs(root_y - (old_y + 5.0)) <= root_motion.ROOT_TRANSLATION_TOLERANCE
for source, exported in manual_bake.joint_map:
    source_matrix = cmds.xform(source, query=True, worldSpace=True, matrix=True)
    export_matrix = cmds.xform(exported, query=True, worldSpace=True, matrix=True)
    assert root_motion._translation_distance(source_matrix, export_matrix) <= root_motion.TRANSLATION_TOLERANCE
    assert root_motion._orientation_error_degrees(source_matrix, export_matrix) <= root_motion.ORIENTATION_TOLERANCE_DEGREES
    assert tuple(source_matrix) == source_before[source]

# Native trail graph remains the same and follows Guide DG edits.
cmds.dgdirty(root_trail.node)
assert cmds.ls(root_trail.node, uuid=True)[0] == root_trail_uuid
assert cmds.ls(path_trail.node, uuid=True)[0] == path_trail_uuid

# Rebase is Bake-only and cannot rewrite authored Guide curves.
signature_before_rebase = root_guide.curve_signature(guide)
manager.set_rebase_start_root(record, True)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_STALE
rebased = root_motion.bake_root_motion(manager, record)
assert rebased.validation.passed
assert root_guide.curve_signature(guide) == signature_before_rebase
cmds.currentTime(record.start_frame)
identity = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]
assert max(
    abs(a - b)
    for a, b in zip(
        cmds.xform(rebased.export_root, query=True, worldSpace=True, matrix=True),
        identity,
    )
) < 1.0e-4

# Fundamental extraction failure does not alter an existing Guide or Bake.
signature_before_failure = root_guide.curve_signature(guide)
root_uuid_before_failure = cmds.ls(rebased.export_root, uuid=True)[0]
original_visualization_resolver = root_motion.visualization_for_generator


def missing_visualization(_generator):
    raise root_motion.RootMotionError("fixture Visualization missing")


root_motion.visualization_for_generator = missing_visualization
try:
    root_motion.extract_root_motion(manager, record, overwrite_modified=True)
except root_motion.RootMotionError as exc:
    assert "Visualization missing" in str(exc)
else:
    raise AssertionError("Fundamental extraction failure incorrectly fell back")
finally:
    root_motion.visualization_for_generator = original_visualization_resolver
assert root_guide.curve_signature(guide) == signature_before_failure
assert cmds.ls(rebased.export_root, uuid=True)[0] == root_uuid_before_failure

# Scene persistence retains Guide identity, artist curves, and Ready Bake state.
with tempfile.TemporaryDirectory(prefix="mme_root_guide_") as directory:
    scene_path = os.path.join(directory, "root_guide.ma")
    cmds.file(rename=scene_path)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene_path, open=True, force=True)
    reopened_manager = clip_manager.ClipManager()
    reopened_record = reopened_manager.get(record.record_id)
    reopened_guide = root_guide.guide_for_record(reopened_record, required=True)
    assert cmds.ls(reopened_guide, uuid=True)[0] == guide_uuid
    assert root_guide.state(reopened_manager, reopened_record).modified
    assert root_motion.preparation_state(
        reopened_manager, reopened_record
    ).state == root_motion.PREP_READY
    reextracted = root_motion.extract_root_motion(
        reopened_manager, reopened_record, overwrite_modified=True
    )
    assert cmds.ls(reextracted.guide, uuid=True)[0] == guide_uuid
    assert not root_guide.is_artist_modified(reextracted.guide)
    assert root_motion.preparation_state(
        reopened_manager, reopened_record
    ).state == root_motion.PREP_STALE

print("ROOT_GUIDE_MANUAL_TRANSLATE_Y_DELTA", 5.0)
print("ROOT_GUIDE_POSE_VALIDATION", manual_bake.validation)
print("MOTIONMAKER_EXTENDED_ROOT_GUIDE_WORKFLOW_OK")
