"""Disposable real MotionMaker -> Visualization -> export-root integration test."""

import os
import sys
import tempfile
from dataclasses import replace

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
    game_exporter,
    reference_mesh,
    root_motion,
)


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")

character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="root_motion_service_test",
    characterVersion=1,
)[0]

# A second Generator proves that Clip UUID ownership, not scene order, chooses
# the Visualization/root source.
generator_a = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator_a, addPathLocator=True)
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]

generator_b = cmds.motionMaker(character, addGenerator=True)[0]
path_b = cmds.motionMaker(generator_b, addPathLocator=True)[0]
action_b = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]
visualization_b = cmds.motionMaker(generator_b, avs=True)[0]
assert cmds.getAttr(generator_b + ".pathFollowMode") == 0  # Free

# Curved, rising/falling Ground path. The generated Visualization retains the
# real Free-mode trajectory and supplies clean ground Y/yaw.
for frame, translate in (
    (1, (0.0, 0.0, 0.0)),
    (30, (10.0, 8.0, 90.0)),
    (60, (65.0, 16.0, 180.0)),
    (90, (130.0, 4.0, 225.0)),
):
    for axis, value in zip("XYZ", translate):
        cmds.setKeyframe(path_b, attribute="translate" + axis, time=frame, value=value)

manager = clip_manager.ClipManager()
record = manager.add("Curved Ground", generator_b, action_b, 25, 48)
cmds.setAttr(generator_a + ".generatorEnabled", False)
cmds.setAttr(generator_b + ".generatorEnabled", True)
assert manager.generate(record) is not False

discovery = character_export.discover_character_skeleton(character)
source_skin_state = {
    skin: (
        cmds.ls(skin, uuid=True)[0],
        tuple(cmds.ls(cmds.skinCluster(skin, query=True, influence=True) or [], uuid=True)),
    )
    for skin in discovery.skin_clusters
}
authoring_parents = {
    joint: tuple(cmds.listRelatives(joint, parent=True, fullPath=True) or [])
    for joint in discovery.production_joints
}
result = root_motion.prepare_clip(manager, record)
assert result.generator == cmds.ls(generator_b, long=True)[0]
assert result.visualization == cmds.ls(visualization_b, long=True)[0]
assert result.validation.passed
assert result.validation.max_pose_translation_error <= root_motion.TRANSLATION_TOLERANCE
assert (
    result.validation.max_pose_orientation_error_degrees
    <= root_motion.ORIENTATION_TOLERANCE_DEGREES
)
assert result.pivot.local_z > 0.0
assert len(result.joint_map) == len(authoring_parents)
assert len(result.joint_map) > len(discovery.generated_joints)
assert result.production_joint_count == len(discovery.production_joints)
assert result.generated_joint_count == len(discovery.generated_joints)
assert cmds.nodeType(result.export_root) == "joint"
assert not (cmds.listRelatives(result.export_root, parent=True) or [])
assert cmds.getAttr(result.export_root + "." + root_motion.EXPORT_RECORD_ATTR) == record.record_id
animation_members = cmds.ls(
    cmds.sets(result.animation_export_set, query=True) or [], long=True
) or []
animation_member_uuids = set(cmds.ls(animation_members, uuid=True) or [])
expected_animation_nodes = [result.export_root, *(node for _source, node in result.joint_map)]
assert animation_member_uuids == set(cmds.ls(expected_animation_nodes, uuid=True) or [])
assert len(animation_members) == 57
assert all(cmds.nodeType(node) == "joint" for node in animation_members)
assert result.export_root.split("|")[-1].endswith(":root")
assert result.skeletal_mesh_export_set == ""
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
assert game_exporter.sync_status(manager, record) == "Not Synced"
assert root_motion.ensure_export_joint_visibility(result.export_root) == 57
assert all(
    cmds.getAttr(node + ".visibility")
    for node in [result.export_root, *(node for _source, node in result.joint_map)]
)
export_container = export_organization.find_export_container(character)
assert export_container
export_container_uuid = cmds.ls(export_container, uuid=True)[0]
root_world_before_container_refresh = cmds.xform(
    result.export_root, query=True, worldSpace=True, matrix=True
)
assert export_organization.ensure_export_container(
    character, canonical_root=result.export_root
) == export_container
assert not (cmds.listRelatives(result.export_root, parent=True) or [])
assert cmds.xform(result.export_root, query=True, worldSpace=True, matrix=True) == root_world_before_container_refresh
assert not character_export.find_export_set(
    character, character_export.SKELETAL_MESH_SET_ROLE
)
for source, exported in result.joint_map:
    assert source.split("|")[-1].split(":")[-1] == exported.split("|")[-1].split(":")[-1]
    assert cmds.getAttr(source + ".rotateOrder") == cmds.getAttr(exported + ".rotateOrder")
    source_orient = cmds.getAttr(source + ".jointOrient")[0]
    export_orient = cmds.getAttr(exported + ".jointOrient")[0]
    assert max(abs(a - b) for a, b in zip(source_orient, export_orient)) < 1.0e-8
for source, parents in authoring_parents.items():
    assert tuple(cmds.listRelatives(source, parent=True, fullPath=True) or []) == parents

# Build the independent reference asset once. Subsequent Clip preparation must
# retain canonical joint, mesh and SkinCluster identities.
cmds.setAttr(character + ".CharacterResolution", 1)
reference = reference_mesh.prepare_character(character)
reference_group_uuid = cmds.ls(reference.reference_group, uuid=True)[0]
reference_mesh_uuids = tuple(cmds.ls(reference.prepared_meshes, uuid=True))
reference_skin_uuids = tuple(
    cmds.ls((cmds.ls(cmds.listHistory(mesh) or [], type="skinCluster") or [""])[0], uuid=True)[0]
    for mesh in reference.prepared_meshes
)
reference_set_members = tuple(sorted(
    cmds.ls(cmds.sets(reference.skeletal_mesh_export_set, query=True) or [], uuid=True)
))

# Repeated Prepare validates through a shadow but commits curves in-place.
first_uuid = cmds.ls(result.export_root, uuid=True)[0]
game_exporter.sync_clip(manager, record)
assert game_exporter.sync_status(manager, record) == "Synced"
assert root_motion.mark_clip_stale(manager, record)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_STALE
assert game_exporter.sync_status(manager, record) == "Synced"
rebuilt = root_motion.prepare_clip(manager, record)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
assert game_exporter.sync_status(manager, record) == "Synced"
assert rebuilt.validation.passed
assert cmds.ls(rebuilt.export_root, uuid=True)[0] == first_uuid
assert cmds.ls(reference_mesh.find_reference_group(character), uuid=True)[0] == reference_group_uuid
assert tuple(cmds.ls(reference.prepared_meshes, uuid=True)) == reference_mesh_uuids
assert tuple(
    cmds.ls((cmds.ls(cmds.listHistory(mesh) or [], type="skinCluster") or [""])[0], uuid=True)[0]
    for mesh in reference.prepared_meshes
) == reference_skin_uuids
assert tuple(sorted(
    cmds.ls(cmds.sets(reference.skeletal_mesh_export_set, query=True) or [], uuid=True)
)) == reference_set_members
assert export_organization.find_export_container(character) == export_container
assert reference.reference_group in export_organization.container_nodes(export_container)
assert len(root_motion.find_prepared_roots(record.record_id)) == 1
export_namespaces = [
    namespace
    for namespace in (cmds.namespaceInfo(listOnlyNamespaces=True, recurse=True) or [])
    if namespace.split(":")[-1].startswith("MMEExport_")
]
assert len(export_namespaces) == 1, export_namespaces

# Export names live in a private namespace, so the native Character lookup and
# normal regeneration remain valid after Prepare.
assert manager.generate(record) is not False

# A second Clip from a different Generator is baked into the same canonical
# skeleton. The first range survives the shadow rebuild byte-for-value at its
# sampled output start.
generator_d = cmds.motionMaker(character, addGenerator=True)[0]
path_d = cmds.motionMaker(generator_d, addPathLocator=True)[0]
action_d = cmds.motionMaker(generator_d, addActionStyle="basic_wolf")[0]
visualization_d = cmds.motionMaker(generator_d, avs=True)[0]
for frame, translate in ((73, (0.0, 0.0, 0.0)), (132, (-80.0, 3.0, 125.0))):
    for axis, value in zip("XYZ", translate):
        cmds.setKeyframe(path_d, attribute="translate" + axis, time=frame, value=value)
second = manager.add("Second Generator", generator_d, action_d, 97, 108)
cmds.setAttr(generator_b + ".generatorEnabled", False)
cmds.setAttr(generator_d + ".generatorEnabled", True)
assert manager.generate(second) is not False
cmds.currentTime(record.start_frame)
old_a_root = cmds.xform(rebuilt.export_root, query=True, worldSpace=True, matrix=True)
second_result = root_motion.prepare_clip(manager, second)
assert second_result.validation.passed
assert second_result.export_root == rebuilt.export_root
assert len(root_motion.find_character_export_roots(character)) == 1
assert len(root_motion._prepared_entries(second_result.export_root)) == 2
cmds.currentTime(record.start_frame)
new_a_root = cmds.xform(second_result.export_root, query=True, worldSpace=True, matrix=True)
assert max(abs(a - b) for a, b in zip(old_a_root, new_a_root)) < 1.0e-8
assert second_result.visualization == cmds.ls(visualization_d, long=True)[0]
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
assert root_motion.preparation_state(manager, second).state == root_motion.PREP_READY
assert root_motion.mark_clip_stale(manager, second)
assert root_motion.preparation_state(manager, second).state == root_motion.PREP_STALE
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
second_result = root_motion.prepare_clip(manager, second)
assert root_motion.preparation_state(manager, second).state == root_motion.PREP_READY
for source_skin, state in source_skin_state.items():
    assert cmds.ls(source_skin, uuid=True)[0] == state[0]
    assert tuple(
        cmds.ls(cmds.skinCluster(source_skin, query=True, influence=True) or [], uuid=True)
    ) == state[1]

# An unchanged Ready Bake validates the live canonical range and performs no
# shadow build, curve rewrite or Maya Undo command. This is the common second
# pass in production batch workflows and prevents duplicate Undo retention.
cmds.flushUndo()
ready_nodes = set(cmds.ls(long=True) or [])
ready_curves = set(cmds.ls(type="animCurve", long=True) or [])
original_create_export_root = root_motion._create_export_root


def unexpected_ready_shadow(*args, **kwargs):
    raise AssertionError("A verified Ready Bake rebuilt a shadow hierarchy")


root_motion._create_export_root = unexpected_ready_shadow
try:
    ready_result = root_motion.bake_root_motion(manager, second)
finally:
    root_motion._create_export_root = original_create_export_root
assert ready_result.validation.passed
assert ready_result.validation_stages[0][0] == "existing_current"
assert set(cmds.ls(long=True) or []) == ready_nodes
assert set(cmds.ls(type="animCurve", long=True) or []) == ready_curves
assert not cmds.undoInfo(query=True, undoName=True)

# Ready metadata cannot hide live canonical corruption. A changed keyed value
# fails the no-op validation, takes the normal range-local rebuild path and
# remains one reversible Maya Undo item.
canonical_root = ready_result.export_root
corrupt_time = second.start_frame
clean_root_x = float(cmds.getAttr(canonical_root + ".translateX", time=corrupt_time))
cmds.setKeyframe(
    canonical_root,
    attribute="translateX",
    time=corrupt_time,
    value=clean_root_x + 5.0,
)
assert root_motion.preparation_state(manager, second).state == root_motion.PREP_READY
cmds.flushUndo()
repaired = root_motion.bake_root_motion(manager, second)
assert repaired.validation.passed
assert repaired.validation_stages[-1][0] == "committed_final"
assert abs(cmds.getAttr(canonical_root + ".translateX", time=corrupt_time) - clean_root_x) < 1.0e-8
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Prepare Root Motion"
cmds.undo()
assert abs(
    cmds.getAttr(canonical_root + ".translateX", time=corrupt_time)
    - (clean_root_x + 5.0)
) < 1.0e-8
cmds.redo()
assert abs(cmds.getAttr(canonical_root + ".translateX", time=corrupt_time) - clean_root_x) < 1.0e-8

# A failure after shadow baking/validation begins cannot corrupt either already
# committed range.
committed_uuid = cmds.ls(second_result.export_root, uuid=True)[0]
original_validator = root_motion.validate_prepared_hierarchy


def forced_failure(*args, **kwargs):
    return replace(
        original_validator(*args, **kwargs),
        max_pose_translation_error=root_motion.TRANSLATION_TOLERANCE * 10.0,
    )


root_motion.validate_prepared_hierarchy = forced_failure
try:
    root_motion.prepare_clip(manager, second)
except root_motion.RootMotionError as exc:
    assert "validation" in str(exc)
else:
    raise AssertionError("Forced shadow validation failure unexpectedly committed")
finally:
    root_motion.validate_prepared_hierarchy = original_validator
assert cmds.ls(second_result.export_root, uuid=True)[0] == committed_uuid
assert len(root_motion._prepared_entries(second_result.export_root)) == 2

# The narrower post-delete namespace/name commit boundary is also recoverable
# through the single undo chunk.
original_commit = root_motion._commit_animation_to_existing


def forced_commit_failure(*args, **kwargs):
    raise root_motion.RootMotionError("forced commit boundary failure")


root_motion._commit_animation_to_existing = forced_commit_failure
assert root_motion.mark_clip_stale(manager, second)
try:
    root_motion.prepare_clip(manager, second)
except root_motion.RootMotionError as exc:
    assert "commit boundary" in str(exc)
else:
    raise AssertionError("Forced commit failure unexpectedly succeeded")
finally:
    root_motion._commit_animation_to_existing = original_commit
restored_root = root_motion.find_character_export_roots(character)
assert len(restored_root) == 1
assert cmds.ls(restored_root[0], uuid=True)[0] == committed_uuid
assert len(root_motion._prepared_entries(restored_root[0])) == 2

# Missing Visualization fails explicitly and never falls back to pelvis/Path.
missing_record = manager.add("Missing Vis", generator_a, action_a, 157, 168)
try:
    root_motion.prepare_clip(manager, missing_record)
except root_motion.RootMotionError as exc:
    assert "Visualization" in str(exc)
else:
    raise AssertionError("A missing Visualization silently fell back to another source")

# Creating Visualization after generation does not invent output data.
generator_c = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator_c, addPathLocator=True)
action_c = cmds.motionMaker(generator_c, addActionStyle="basic_wolf")[0]
cmds.motionMaker(generator_c, avs=True)
insufficient = manager.add("Insufficient Vis", generator_c, action_c, 217, 228)
try:
    root_motion.prepare_clip(manager, insufficient)
except root_motion.RootMotionError as exc:
    assert "per-frame generated data" in str(exc)
else:
    raise AssertionError("Unkeyed after-the-fact Visualization was accepted")

# Preparation fingerprints are scene-persistent and Clip source/range edits are
# derived stale state; exporter mappings are not involved.
original_end = record.end_frame
manager.update(record.record_id, end_frame=original_end - 1)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_STALE
manager.update(record.record_id, end_frame=original_end)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_READY
alternate_action = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]
manager.update(record.record_id, action_style=alternate_action)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_STALE
manager.update(record.record_id, action_style=action_b)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_READY
manager.update(record.record_id, generator=generator_d, action_style=action_d)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_STALE
manager.update(record.record_id, generator=generator_b, action_style=action_b)
assert root_motion.preparation_state(manager, manager.get(record.record_id)).state == root_motion.PREP_READY
with tempfile.TemporaryDirectory(prefix="mme_preparation_state_") as directory:
    scene_path = os.path.join(directory, "preparation_state.ma")
    cmds.file(rename=scene_path)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene_path, open=True, force=True)
    reloaded_manager = clip_manager.ClipManager()
    reloaded_record = reloaded_manager.get(record.record_id)
    reloaded_character = cmds.ls(type=clip_manager.CHARACTER_NODE_TYPE, long=True)[0]
    assert cmds.ls(
        export_organization.find_export_container(reloaded_character), uuid=True
    )[0] == export_container_uuid
    assert root_motion.preparation_state(
        reloaded_manager, reloaded_record
    ).state == root_motion.PREP_READY

print("ROOT_EXPORT", rebuilt.export_root)
print("PIVOT_OFFSET", rebuilt.pivot.local_offset)
print("VALIDATION", rebuilt.validation)
print("MOTIONMAKER_EXTENDED_ROOT_MOTION_SERVICE_OK")
