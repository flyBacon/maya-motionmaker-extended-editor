"""Disposable one-time active-resolution reference mesh transaction test."""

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

from motionmaker_extended import character_export, reference_mesh, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(addCharacter="adsk_canine", namespace="reference_mesh", characterVersion=1)[0]
cmds.setAttr(character + ".CharacterResolution", 1)
discovery = character_export.discover_character_skeleton(character)
source_skin_state = {
    skin: (cmds.ls(skin, uuid=True)[0], tuple(cmds.ls(cmds.skinCluster(skin, q=True, influence=True), uuid=True)))
    for skin in discovery.skin_clusters
}
assert not root_motion.find_character_export_roots(character)
result = reference_mesh.prepare_character(character)
assert result.resolution_label == "low"
assert len(result.source_meshes) == 2
assert len(result.prepared_meshes) == 2
assert result.inventory_mesh_count == 5
assert result.validation.passed
assert result.validation.max_absolute_weight_error <= reference_mesh.WEIGHT_TOLERANCE
assert result.validation.max_vertex_weight_error_sum <= reference_mesh.WEIGHT_TOLERANCE
assert result.validation.deformation_joint_count > 0
reference_metrics = result.reference_validation
assert reference_metrics.passed
assert reference_metrics.production_joint_count == 56
assert reference_metrics.skin_influence_joint_count == 46
assert reference_metrics.non_influence_joint_count == 10
assert reference_metrics.max_influence_reference_matrix_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert reference_metrics.max_non_influence_reference_matrix_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert reference_metrics.max_mesh_transform_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert reference_metrics.max_bind_pre_matrix_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert reference_metrics.max_geom_matrix_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert len(root_motion.find_character_export_roots(character)) == 1
canonical_joints = [
    result.canonical_root,
    *(cmds.listRelatives(
        result.canonical_root, allDescendents=True, fullPath=True, type="joint"
    ) or []),
]
assert len(canonical_joints) == 57
assert all(cmds.getAttr(node + ".visibility") for node in canonical_joints)
identity = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]
matrix_error = lambda a, b: max(abs(float(x) - float(y)) for x, y in zip(a, b))
assert matrix_error(cmds.xform(result.canonical_root, q=True, ws=True, m=True), identity) < 1.0e-8
for mesh in result.prepared_meshes:
    assert matrix_error(cmds.xform(mesh, q=True, ws=True, m=True), identity) < 1.0e-8

# The canonical bind/reference metadata must use the same body-centred frame
# for all 46 influence and 10 non-influence/terminal production joints.
rig = root_motion.ensure_character_export_rig(character)
joint_map = dict(rig.joint_map)
influence_sources = set(discovery.skin_influences)
influence_error = non_influence_error = 0.0
for source, exported in joint_map.items():
    expected = root_motion._reference_matrix(source)
    expected[12] -= float(rig.pivot.gait_centroid_world[0])
    expected[14] -= float(rig.pivot.gait_centroid_world[2])
    error = matrix_error(expected, root_motion._reference_matrix(exported))
    if source in influence_sources:
        influence_error = max(influence_error, error)
    else:
        non_influence_error = max(non_influence_error, error)
assert influence_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
assert non_influence_error <= reference_mesh.REFERENCE_MATRIX_TOLERANCE
members = cmds.ls(cmds.sets(result.skeletal_mesh_export_set, query=True) or [], long=True) or []
assert result.canonical_root in members
assert set(result.prepared_meshes).issubset(members)
for skin, state in source_skin_state.items():
    assert cmds.ls(skin, uuid=True)[0] == state[0]
    assert tuple(cmds.ls(cmds.skinCluster(skin, q=True, influence=True), uuid=True)) == state[1]

first_group_uuid = cmds.ls(result.reference_group, uuid=True)[0]
first_root_uuid = cmds.ls(result.canonical_root, uuid=True)[0]
rebuilt = reference_mesh.prepare_character(character)
assert rebuilt.validation.passed
assert cmds.ls(rebuilt.canonical_root, uuid=True)[0] == first_root_uuid
assert cmds.ls(rebuilt.reference_group, uuid=True)[0] != first_group_uuid
assert len(cmds.ls(type="transform", long=True)) > 0
assert reference_mesh.find_reference_group(character) == rebuilt.reference_group

# Ownership survives ordinary Maya scene serialization/reload.
with tempfile.TemporaryDirectory(prefix="mme_reference_mesh_") as directory:
    scene_path = os.path.join(directory, "reference_mesh.ma")
    cmds.file(rename=scene_path)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene_path, open=True, force=True)
    character = (cmds.ls(type="momaCharacter", long=True) or [""])[0]
    reloaded_group = reference_mesh.find_reference_group(character)
    assert reloaded_group
    assert cmds.ls(reloaded_group, uuid=True)[0] == cmds.ls(rebuilt.reference_group, uuid=True)[0]
    assert not reference_mesh.reference_mesh_status(character).stale
    # 0.12.1-0.12.3 reference assets used schema 1 and retained the centre
    # conversion on mesh DAG transforms. They must never look current in 0.12.4.
    cmds.setAttr(reloaded_group + "." + reference_mesh.REFERENCE_SCHEMA_ATTR, 1)
    assert reference_mesh.reference_mesh_status(character).stale
    cmds.setAttr(
        reloaded_group + "." + reference_mesh.REFERENCE_SCHEMA_ATTR,
        reference_mesh.REFERENCE_SCHEMA_VERSION,
    )
    assert not reference_mesh.reference_mesh_status(character).stale

cmds.setAttr(character + ".CharacterResolution", 0)
status = reference_mesh.reference_mesh_status(character)
assert status.stale and status.prepared_resolution == "low" and status.current_resolution == "high"

committed_uuid = cmds.ls(rebuilt.reference_group, uuid=True)[0]
original_validator = reference_mesh.validate_skin_transfer
def fail_validation(*args, **kwargs):
    return replace(original_validator(*args, **kwargs), max_absolute_weight_error=1.0)
reference_mesh.validate_skin_transfer = fail_validation
try:
    reference_mesh.prepare_character(character)
except reference_mesh.ReferenceMeshError:
    pass
else:
    raise AssertionError("Failed reference build replaced the committed asset")
finally:
    reference_mesh.validate_skin_transfer = original_validator
assert cmds.ls(reference_mesh.find_reference_group(character), uuid=True)[0] == committed_uuid

high = reference_mesh.prepare_character(character)
assert high.resolution_label == "high"
assert len(high.source_meshes) == 2 and len(high.prepared_meshes) == 2
assert high.validation.passed
assert high.skeletal_mesh_export_set == rebuilt.skeletal_mesh_export_set
high_members = cmds.ls(cmds.sets(high.skeletal_mesh_export_set, query=True) or [], long=True) or []
assert set(high.prepared_meshes).issubset(high_members)
assert len([node for node in high_members if cmds.nodeType(node) == "transform"]) == 2
assert not reference_mesh.reference_mesh_status(character).stale

cmds.setAttr(character + ".CharacterResolution", 2)
try:
    reference_mesh.prepare_character(character)
except reference_mesh.ReferenceMeshError as exc:
    assert "Bounding Box" in str(exc)
else:
    raise AssertionError("Bounding Box proxy was accepted as reference mesh")
cmds.setAttr(character + ".CharacterResolution", 3)
try:
    reference_mesh.prepare_character(character)
except reference_mesh.ReferenceMeshError as exc:
    assert "None" in str(exc)
else:
    raise AssertionError("None resolution was accepted")

# A second Character receives strictly separate canonical/reference ownership.
other = cmds.motionMaker(addCharacter="adsk_canine", namespace="reference_mesh_other", characterVersion=1)[0]
cmds.setAttr(other + ".CharacterResolution", 1)
other_result = reference_mesh.prepare_character(other)
assert other_result.reference_group != reference_mesh.find_reference_group(character)
assert other_result.canonical_root != rebuilt.canonical_root
assert other_result.skeletal_mesh_export_set != rebuilt.skeletal_mesh_export_set
print("MOTIONMAKER_EXTENDED_REFERENCE_MESH_SERVICE_OK", result.validation)
