"""Semantic all-vertex and non-root deformation validation on shipped canine Low."""

import os
import sys
import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds
import maya.api.OpenMaya as om

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, reference_mesh, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(addCharacter="adsk_canine", namespace="skin_semantic", characterVersion=1)[0]
cmds.setAttr(character + ".CharacterResolution", 1)
result = reference_mesh.prepare_character(character)
metrics = result.validation
assert metrics.mesh_count == 2
assert metrics.vertex_count > 0
assert metrics.influence_count > 1
assert metrics.nonzero_weight_count > metrics.vertex_count
assert metrics.max_absolute_weight_error <= 1.0e-8
assert metrics.max_vertex_weight_error_sum <= 1.0e-8
assert metrics.max_normalization_error <= 1.0e-6
assert metrics.deformation_joint_count >= 1
assert metrics.max_test_vertex_displacement > reference_mesh.DEFORMATION_TOLERANCE
assert result.reference_validation.passed
assert result.reference_validation.production_joint_count == 56
assert result.reference_validation.skin_influence_joint_count == 46
assert result.reference_validation.non_influence_joint_count == 10
identity = list(om.MMatrix())
matrix_error = lambda a, b: max(abs(float(x) - float(y)) for x, y in zip(a, b))
for mesh in result.prepared_meshes:
    assert matrix_error(cmds.xform(mesh, q=True, ws=True, m=True), identity) < 1.0e-8
    skins = cmds.ls(cmds.listHistory(mesh) or [], type="skinCluster") or []
    assert len(skins) == 1
    assert len(cmds.skinCluster(skins[0], query=True, influence=True) or []) > 1

# Bind/reference world geometry is the source representation translated into
# the body-centred ground frame. This is independent of the current Clip/time.
rig = root_motion.ensure_character_export_rig(character)
anchor = (rig.pivot.gait_centroid_world[0], 0.0, rig.pivot.gait_centroid_world[2])
prepared_by_source = {
    cmds.getAttr(mesh + "." + reference_mesh.REFERENCE_MESH_SOURCE_UUID_ATTR): mesh
    for mesh in result.prepared_meshes
}
def world_points(mesh):
    shape = reference_mesh._output_mesh_shape(mesh)
    selection = om.MSelectionList(); selection.add(shape)
    return om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)
max_reference_pose_error = 0.0
for source in result.source_meshes:
    prepared = prepared_by_source[clip_manager.node_uuid(source)]
    a = world_points(source); b = world_points(prepared)
    assert len(a) == len(b)
    error = max(
        ((a[index].x - (b[index].x + anchor[0])) ** 2
         + (a[index].y - b[index].y) ** 2
         + (a[index].z - (b[index].z + anchor[2])) ** 2) ** 0.5
        for index in range(len(a))
    )
    max_reference_pose_error = max(max_reference_pose_error, error)
    assert error < 1.0e-5, error

# Hard deformation equivalence: apply the same temporary offset matrix to
# representative source/canonical non-root joints and compare every Low vertex.
joint_map = dict(rig.joint_map)
source_by_name = {node.split("|")[-1].split(":")[-1]: node for node in joint_map}
max_deformation_equivalence_error = 0.0
for name in ("c_spine_02", "c_neck_01", "l_elbow", "r_knee", "c_tail_04"):
    source_joint = source_by_name[name]
    export_joint = joint_map[source_joint]
    plugs = [source_joint + ".offsetParentMatrix", export_joint + ".offsetParentMatrix"]
    old = []
    for plug in plugs:
        value = cmds.getAttr(plug)
        old.append(value[0] if len(value) == 1 else value)
    delta = om.MEulerRotation(0.08, -0.04, 0.06).asMatrix()
    try:
        for plug, value in zip(plugs, old):
            cmds.setAttr(plug, *list(om.MMatrix(value) * delta), type="matrix")
        cmds.dgdirty(allPlugs=True)
        max_error = 0.0
        for source in result.source_meshes:
            prepared = prepared_by_source[clip_manager.node_uuid(source)]
            a = world_points(source); b = world_points(prepared)
            max_error = max(max_error, max(
                ((a[index].x - (b[index].x + anchor[0])) ** 2
                 + (a[index].y - b[index].y) ** 2
                 + (a[index].z - (b[index].z + anchor[2])) ** 2) ** 0.5
                for index in range(len(a))
            ))
        max_deformation_equivalence_error = max(max_deformation_equivalence_error, max_error)
        assert max_error < 1.0e-4, (name, max_error)
    finally:
        for plug, value in zip(plugs, old):
            cmds.setAttr(plug, *list(value), type="matrix")
        cmds.dgdirty(allPlugs=True)
print(
    "MOTIONMAKER_EXTENDED_SKIN_WEIGHT_TRANSFER_OK",
    metrics,
    "REFERENCE_POSE_ERROR",
    max_reference_pose_error,
    "DEFORMATION_EQUIVALENCE_ERROR",
    max_deformation_equivalence_error,
)
