"""Disposable 0.12.4 reference-root/FBX space provenance probe.

This script never saves a Maya scene and writes FBX files only inside a
TemporaryDirectory.  It deliberately exercises the production canonical rig
and reference-mesh services, then compares their Maya matrices with fresh-Maya
FBX imports.  Run with Maya 2027 mayapy.
"""

from __future__ import annotations

import json
import os
import re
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

from motionmaker_extended import (
    character_export,
    export_organization,
    reference_mesh,
    root_motion,
)


def _matrix(node):
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, matrix=True)]


def _local_matrix(node):
    return [float(value) for value in cmds.xform(node, query=True, objectSpace=True, matrix=True)]


def _translation(matrix):
    return [float(matrix[12]), float(matrix[13]), float(matrix[14])]


def _basename(node):
    return node.split("|")[-1].split(":")[-1]


def _find_joint(basename, ancestor=""):
    matches = [node for node in (cmds.ls(type="joint", long=True) or []) if _basename(node) == basename]
    if ancestor:
        ancestor = (cmds.ls(ancestor, long=True) or [ancestor])[0]
        matches = [node for node in matches if node.startswith(ancestor + "|")]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one joint named {basename}, found {matches}")
    return matches[0]


def _mesh_vertex_bounds(meshes):
    points = []
    for mesh in meshes:
        shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, fullPath=True) or []
        if not shapes:
            continue
        count = int(cmds.polyEvaluate(mesh, vertex=True))
        for index in range(count):
            points.append(cmds.pointPosition(f"{mesh}.vtx[{index}]", world=True))
    if not points:
        return {"min": [], "max": [], "centroid": []}
    return {
        "min": [min(point[axis] for point in points) for axis in range(3)],
        "max": [max(point[axis] for point in points) for axis in range(3)],
        "centroid": [sum(point[axis] for point in points) / len(points) for axis in range(3)],
    }


def _skin_bind_pre_for_joint(mesh, joint):
    history = cmds.ls(cmds.listHistory(mesh) or [], type="skinCluster") or []
    if len(history) != 1:
        raise RuntimeError(f"Expected one skinCluster for {mesh}, found {history}")
    skin = history[0]
    joint_uuid = (cmds.ls(joint, uuid=True) or [""])[0]
    for index in cmds.getAttr(skin + ".matrix", multiIndices=True) or []:
        influence = cmds.listConnections(
            f"{skin}.matrix[{index}]", source=True, destination=False, type="joint"
        ) or []
        if influence and (cmds.ls(influence[0], uuid=True) or [""])[0] == joint_uuid:
            values = cmds.getAttr(f"{skin}.bindPreMatrix[{index}]")
            return [float(value) for value in values]
    raise RuntimeError(f"{joint} is not an influence of {skin}")


def _snapshot(label, root, pelvis, meshes):
    root_world = _matrix(root)
    pelvis_world = _matrix(pelvis)
    parent = (cmds.listRelatives(root, parent=True, fullPath=True) or [""])[0]
    return {
        "label": label,
        "root": root,
        "root_parent": parent,
        "root_world_translation": _translation(root_world),
        "root_local_translation": _translation(_local_matrix(root)),
        "root_world_rotation": cmds.xform(root, query=True, worldSpace=True, rotation=True),
        "pelvis": pelvis,
        "pelvis_world_translation": _translation(pelvis_world),
        "pelvis_local_translation": _translation(_local_matrix(pelvis)),
        "meshes": list(meshes),
        "mesh_world_matrices": {mesh: _matrix(mesh) for mesh in meshes},
        "mesh_vertex_bounds": _mesh_vertex_bounds(meshes),
        "first_mesh_pelvis_bind_pre_translation": (
            _translation(_skin_bind_pre_for_joint(meshes[0], pelvis)) if meshes else []
        ),
    }


def _export_selected(path, members, move_roots=()):
    saved = {node: _matrix(node) for node in move_roots}
    try:
        # Maya Game Exporter's Move to Origin proc zeroes top selected roots
        # temporarily, exports, then restores.  Reproduce that documented MEL
        # behavior explicitly so the probe does not depend on an open UI/preset.
        for node in move_roots:
            cmds.xform(node, worldSpace=True, translation=(0.0, 0.0, 0.0))
            cmds.xform(node, worldSpace=True, rotation=(0.0, 0.0, 0.0))
        cmds.select(members, replace=True)
        mel.eval("FBXResetExport")
        mel.eval("FBXExportAnimationOnly -v false")
        mel.eval("FBXExportInputConnections -v true")
        mel.eval("FBXExportIncludeChildren -v true")
        mel.eval("FBXExportSkins -v true")
        mel.eval('FBXExportUpAxis "y"')
        mel.eval("FBXExportInAscii -v true")
        escaped = path.replace("\\", "/").replace('"', '\\"')
        mel.eval(f'FBXExport -f "{escaped}" -s')
    finally:
        for node, matrix in saved.items():
            if cmds.objExists(node):
                cmds.xform(node, worldSpace=True, matrix=matrix)


def _import_snapshot(path, label):
    cmds.file(new=True, force=True)
    escaped = path.replace("\\", "/").replace('"', '\\"')
    mel.eval("FBXResetImport")
    mel.eval(f'FBXImport -f "{escaped}"')
    root = _find_joint("root")
    pelvis = _find_joint("c_pelvis")
    meshes = []
    for shape in cmds.ls(type="mesh", long=True) or []:
        if bool(cmds.getAttr(shape + ".intermediateObject")):
            continue
        parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        if parents:
            meshes.append(parents[0])
    return _snapshot(label, root, pelvis, sorted(set(meshes)))


def _raw_fbx_model_transforms(path):
    """Extract relevant raw ASCII FBX Lcl Translation properties."""

    with open(path, "r", encoding="utf-8", errors="replace") as stream:
        text = stream.read()
    result = {}
    pattern = re.compile(r'Model:\s+\d+,\s+"Model::([^"]+)",\s+"([^"]+)"\s*\{')
    for match in pattern.finditer(text):
        name, model_type = match.group(1), match.group(2)
        if not any(token in name for token in ("root", "c_pelvis", "geo_low")):
            continue
        depth = 1
        cursor = match.end()
        while depth and cursor < len(text):
            if text[cursor] == "{":
                depth += 1
            elif text[cursor] == "}":
                depth -= 1
            cursor += 1
        block = text[match.end():cursor]
        translation = re.search(
            r'P:\s+"Lcl Translation"[^\r\n]*?,\s*([-+0-9.eE]+),\s*([-+0-9.eE]+),\s*([-+0-9.eE]+)',
            block,
        )
        result[name] = {
            "type": model_type,
            "lcl_translation": (
                [float(translation.group(index)) for index in (1, 2, 3)]
                if translation else [0.0, 0.0, 0.0]
            ),
        }
    return result


def _raw_fbx_model_names(path):
    with open(path, "r", encoding="utf-8", errors="replace") as stream:
        text = stream.read()
    return sorted(
        (name, model_type)
        for name, model_type in re.findall(
            r'Model:\s+\d+,\s+"Model::([^"]+)",\s+"([^"]+)"\s*\{', text
        )
    )


def _raw_fbx_contains(path, value):
    with open(path, "r", encoding="utf-8", errors="replace") as stream:
        return str(value) in stream.read()


cmds.loadPlugin("motionMaker", quiet=True)
cmds.loadPlugin("fbxmaya", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="reference_offset_probe", characterVersion=1
)[0]
cmds.setAttr(character + ".CharacterResolution", 1)  # shipped Low enum
discovery = character_export.discover_character_skeleton(character)
source_pelvis = discovery.source_root
source_reference = root_motion._reference_matrix(source_pelvis)
prepared = reference_mesh.prepare_character(character)
root = prepared.canonical_root
pelvis = _find_joint("c_pelvis", root)
members = cmds.ls(cmds.sets(prepared.skeletal_mesh_export_set, query=True) or [], long=True) or []
reference_group = prepared.reference_group
export_container = export_organization.find_export_container(character)
pivot = root_motion.calculate_body_centered_pivot(
    character, list(discovery.generated_joints)
)

results = {
    "pivot_gait_centroid_world": list(pivot.gait_centroid_world),
    "pivot_local_offset": list(pivot.local_offset),
    "source_pelvis_reference_translation": _translation(source_reference),
    "source_pelvis_world_translation_at_build_time": _translation(_matrix(source_pelvis)),
    "maya_pre_export": _snapshot("maya_pre_export", root, pelvis, prepared.prepared_meshes),
    "skeletal_mesh_set_members": members,
    "reference_group_world_translation": _translation(_matrix(reference_group)),
    "export_container": export_container,
    "reference_space_validation": prepared.reference_validation.__dict__,
}

with tempfile.TemporaryDirectory(prefix="mme_reference_root_offset_") as directory:
    off_path = os.path.join(directory, "move_to_origin_off.fbx")
    on_path = os.path.join(directory, "move_to_origin_on.fbx")
    _export_selected(off_path, members)
    # These are the two top roots selected indirectly by the production object
    # set: canonical joint root and reference-mesh group. Both should be identity.
    _export_selected(on_path, members, move_roots=(root, reference_group))
    results["raw_fbx_move_to_origin_off"] = _raw_fbx_model_transforms(off_path)
    results["raw_fbx_move_to_origin_on"] = _raw_fbx_model_transforms(on_path)
    results["raw_fbx_contains_export_container_off"] = _raw_fbx_contains(
        off_path, export_container
    )
    results["raw_fbx_contains_export_container_on"] = _raw_fbx_contains(
        on_path, export_container
    )
    results["raw_fbx_model_names_off"] = _raw_fbx_model_names(off_path)
    results["raw_fbx_model_names_on"] = _raw_fbx_model_names(on_path)
    results["fresh_maya_move_to_origin_off"] = _import_snapshot(off_path, "off")
    results["fresh_maya_move_to_origin_on"] = _import_snapshot(on_path, "on")

print(json.dumps(results, indent=2, sort_keys=True))

anchor_z = float(results["pivot_gait_centroid_world"][2])
maya_root = results["maya_pre_export"]["root_world_translation"]
maya_pelvis = results["maya_pre_export"]["pelvis_world_translation"]
assert max(abs(value) for value in maya_root) < 1.0e-6
assert abs(
    (results["source_pelvis_reference_translation"][2] - anchor_z) - maya_pelvis[2]
) < 1.0e-5
identity = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]
for matrix in results["maya_pre_export"]["mesh_world_matrices"].values():
    assert max(abs(float(a) - float(b)) for a, b in zip(matrix, identity)) < 1.0e-8
assert not any(
    name == export_container for name, _model_type in results["raw_fbx_model_names_off"]
)
assert not any(
    name == export_container for name, _model_type in results["raw_fbx_model_names_on"]
)
for key in ("fresh_maya_move_to_origin_off", "fresh_maya_move_to_origin_on"):
    imported = results[key]
    assert max(abs(value) for value in imported["root_world_translation"]) < 1.0e-5
    assert abs(imported["pelvis_world_translation"][2] - maya_pelvis[2]) < 1.0e-4
    for matrix in imported["mesh_world_matrices"].values():
        assert max(abs(float(a) - float(b)) for a, b in zip(matrix, identity)) < 1.0e-5
print("MOTIONMAKER_EXTENDED_REFERENCE_ROOT_OFFSET_PROBE_OK")
