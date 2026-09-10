"""Disposable 0.12.4 unified reference-space experiment.

The production 0.12.3 service leaves the body-centering translation on each
reference-mesh transform.  This probe builds the same explicit-weight asset but
bakes that whole transform into bind geometry *before* skinning, so the clean
root, all canonical joints, mesh transforms, bindPreMatrix and geomMatrix share
one body-centred reference frame.  It exports Move-to-Origin OFF and validates
all 56 joints after a fresh Maya FBX import.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel


PROJECT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motionmaker_extended")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, reference_mesh, root_motion


IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def _long(node):
    return (cmds.ls(node, long=True) or [str(node)])[0]


def _basename(node):
    return node.split("|")[-1].split(":")[-1]


def _matrix(node):
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, matrix=True)]


def _matrix_error(a, b):
    return max(abs(float(x) - float(y)) for x, y in zip(a, b))


def _point_error(a, b):
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2)


def _world_points(mesh):
    selection = om.MSelectionList()
    selection.add(reference_mesh._output_mesh_shape(mesh))
    return om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)


def _export_selected(path, members):
    cmds.select(members, replace=True)
    mel.eval("FBXResetExport")
    mel.eval("FBXExportAnimationOnly -v false")
    mel.eval("FBXExportInputConnections -v true")
    mel.eval("FBXExportIncludeChildren -v true")
    mel.eval("FBXExportSkins -v true")
    mel.eval('FBXExportUpAxis "y"')
    escaped = path.replace("\\", "/").replace('"', '\\"')
    mel.eval(f'FBXExport -f "{escaped}" -s')


def _joint_matrices_by_basename(root):
    nodes = [root] + (cmds.listRelatives(root, allDescendents=True, fullPath=True, type="joint") or [])
    return {_basename(node): _matrix(node) for node in nodes}


def _joint_local_matrices_by_basename(root):
    nodes = [root] + (cmds.listRelatives(root, allDescendents=True, fullPath=True, type="joint") or [])
    return {
        _basename(node): [float(value) for value in cmds.xform(
            node, query=True, objectSpace=True, matrix=True
        )]
        for node in nodes
    }


def _joint_parents_by_basename(root):
    nodes = [root] + (cmds.listRelatives(root, allDescendents=True, fullPath=True, type="joint") or [])
    return {
        _basename(node): (
            _basename((cmds.listRelatives(node, parent=True, fullPath=True) or [""])[0])
            if cmds.listRelatives(node, parent=True, fullPath=True)
            else ""
        )
        for node in nodes
    }


cmds.loadPlugin("motionMaker", quiet=True)
cmds.loadPlugin("fbxmaya", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="unified_reference_probe", characterVersion=1
)[0]
cmds.setAttr(character + ".CharacterResolution", 1)
discovery = character_export.discover_character_skeleton(character)
resolution = character_export.discover_character_resolution(character, discovery)
rig = root_motion.ensure_character_export_rig(character)
prepared_result = reference_mesh.prepare_character(character)
rig = root_motion.ensure_character_export_rig(character)
joint_map = dict(rig.joint_map)
meshes = list(prepared_result.prepared_meshes)
prepared_by_uuid = {
    cmds.getAttr(mesh + "." + reference_mesh.REFERENCE_MESH_SOURCE_UUID_ATTR): mesh
    for mesh in meshes
}
pairs = []
for source_mesh, source_skin in resolution.active_mesh_skin_clusters:
    mesh = prepared_by_uuid[(cmds.ls(source_mesh, uuid=True) or [""])[0]]
    skins = cmds.ls(cmds.listHistory(mesh) or [], type="skinCluster") or []
    assert len(skins) == 1
    pairs.append((source_mesh, source_skin, mesh, skins[0]))

weight_metrics = prepared_result.validation
assert weight_metrics.passed
assert prepared_result.reference_validation.passed

# All production joints—not only the 46 weighted influences—must equal the
# source bind matrices translated into the same body-centred frame.
active_influence_sources = {
    node
    for _mesh, source_skin in resolution.active_mesh_skin_clusters
    for node in reference_mesh._skin_influence_paths(source_skin)
}
influence_sources = set(discovery.skin_influences)
influence_error = 0.0
non_influence_error = 0.0
for source, exported in joint_map.items():
    expected = root_motion._reference_matrix(source)
    expected[12] -= float(rig.pivot.gait_centroid_world[0])
    expected[14] -= float(rig.pivot.gait_centroid_world[2])
    error = _matrix_error(expected, _matrix(exported))
    if source in influence_sources:
        influence_error = max(influence_error, error)
    else:
        non_influence_error = max(non_influence_error, error)

assert len(joint_map) == 56
assert len(influence_sources) == 46
assert influence_error < 1.0e-5
assert non_influence_error < 1.0e-5
assert all(_matrix_error(_matrix(mesh), IDENTITY) < 1.0e-8 for mesh in meshes)

# The bind geometry is the original representation transformed into the same
# frame, while every mesh transform stays identity.
anchor = om.MVector(
    float(rig.pivot.gait_centroid_world[0]),
    0.0,
    float(rig.pivot.gait_centroid_world[2]),
)
prepared_by_source = {
    source: prepared for source, _skin, prepared, _prepared_skin in pairs
}
vertex_error = 0.0
for source, prepared in prepared_by_source.items():
    source_points = _world_points(source)
    prepared_points = _world_points(prepared)
    assert len(source_points) == len(prepared_points)
    vertex_error = max(
        vertex_error,
        max(_point_error(a - anchor, b) for a, b in zip(source_points, prepared_points)),
    )
assert vertex_error < 1.0e-5

root = rig.export_root
assert _matrix_error(_matrix(root), IDENTITY) < 1.0e-8
pre_export_joints = _joint_matrices_by_basename(root)
pre_export_joint_locals = _joint_local_matrices_by_basename(root)
pre_export_joint_parents = _joint_parents_by_basename(root)
pre_export_mesh_points = {
    _basename(mesh): [tuple(point) for point in _world_points(mesh)] for mesh in meshes
}

with tempfile.TemporaryDirectory(prefix="mme_unified_reference_") as directory:
    path = os.path.join(directory, "move_to_origin_off.fbx")
    _export_selected(path, [root, *meshes])
    cmds.file(new=True, force=True)
    escaped = path.replace("\\", "/").replace('"', '\\"')
    mel.eval("FBXResetImport")
    mel.eval(f'FBXImport -f "{escaped}"')
    imported_root = next(
        node for node in cmds.ls(type="joint", long=True) or [] if _basename(node) == "root"
    )
    imported_joints = _joint_matrices_by_basename(imported_root)
    imported_joint_locals = _joint_local_matrices_by_basename(imported_root)
    imported_joint_parents = _joint_parents_by_basename(imported_root)
    assert set(imported_joints) == set(pre_export_joints)
    assert imported_joint_parents == pre_export_joint_parents
    fbx_joint_error = max(
        _matrix_error(pre_export_joints[name], imported_joints[name])
        for name in pre_export_joints
    )
    fbx_joint_local_error = max(
        _matrix_error(pre_export_joint_locals[name], imported_joint_locals[name])
        for name in pre_export_joint_locals
    )
    imported_meshes = [
        parent
        for shape in cmds.ls(type="mesh", long=True) or []
        if not bool(cmds.getAttr(shape + ".intermediateObject"))
        for parent in (cmds.listRelatives(shape, parent=True, fullPath=True) or [])
    ]
    imported_mesh_transform_error = max(
        _matrix_error(_matrix(mesh), IDENTITY) for mesh in imported_meshes
    )
    imported_mesh_by_name = {_basename(mesh): mesh for mesh in imported_meshes}
    assert set(imported_mesh_by_name) == set(pre_export_mesh_points)
    fbx_vertex_error = 0.0
    for name, expected_points in pre_export_mesh_points.items():
        actual_points = _world_points(imported_mesh_by_name[name])
        assert len(actual_points) == len(expected_points)
        fbx_vertex_error = max(
            fbx_vertex_error,
            max(
                math.sqrt(
                    (expected[0] - actual.x) ** 2
                    + (expected[1] - actual.y) ** 2
                    + (expected[2] - actual.z) ** 2
                )
                for expected, actual in zip(expected_points, actual_points)
            ),
        )
    imported_influences = {
        _basename(node)
        for skin in cmds.ls(type="skinCluster") or []
        for node in cmds.skinCluster(skin, query=True, influence=True) or []
    }

assert fbx_joint_error < 1.0e-4
assert fbx_joint_local_error < 1.0e-4
assert imported_mesh_transform_error < 1.0e-5
assert fbx_vertex_error < 1.0e-4
assert len(imported_influences) == len(active_influence_sources)

print(json.dumps({
    "canonical_root_matrix_error": _matrix_error(pre_export_joints["root"], IDENTITY),
    "mesh_transform_error": 0.0,
    "production_joint_count": len(joint_map),
    "skin_influence_count": len(influence_sources),
    "active_resolution_skin_influence_count": len(active_influence_sources),
    "non_influence_count": len(joint_map) - len(influence_sources),
    "influence_reference_matrix_error": influence_error,
    "non_influence_reference_matrix_error": non_influence_error,
    "body_centred_vertex_error": vertex_error,
    "fbx_off_all_joint_matrix_error": fbx_joint_error,
    "fbx_off_all_joint_local_matrix_error": fbx_joint_local_error,
    "fbx_off_parent_topology_matches": True,
    "fbx_off_mesh_transform_error": imported_mesh_transform_error,
    "fbx_off_all_vertex_error": fbx_vertex_error,
    "fbx_off_skin_influence_count": len(imported_influences),
    "weights": weight_metrics.__dict__,
}, indent=2, sort_keys=True))
print("MOTIONMAKER_EXTENDED_REFERENCE_SPACE_UNIFICATION_PROBE_OK")
