"""Reference mesh bind/reference truth must not depend on currentTime."""

import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, clip_manager, reference_mesh, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="reference_frame", characterVersion=1
)[0]
cmds.setAttr(character + ".CharacterResolution", 1)
rig = root_motion.ensure_character_export_rig(character)
joint_map = dict(rig.joint_map)

# Exercise both the top root and several weighted canonical influences so Maya
# would write dramatically different bindPose values if skinCluster creation
# still sampled the current evaluated pose.
discovery = character_export.discover_character_skeleton(character)
weighted = [joint_map[node] for node in discovery.skin_influences[:5]]
for time, distance in ((-1, 0.0), (40, 250.0), (90, 900.0)):
    cmds.setKeyframe(rig.export_root, attribute="translateX", time=time, value=distance)
    for index, joint in enumerate(weighted):
        cmds.setKeyframe(
            joint, attribute="rotateY", time=time, value=(index + 1) * distance * 0.01
        )


def matrix(value):
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    return tuple(round(float(item), 10) for item in value)


def snapshot(result):
    rig_now = root_motion.ensure_character_export_rig(character)
    joints = dict(rig_now.joint_map)
    bind_pose = {
        clip_manager.node_uuid(source): matrix(cmds.getAttr(export + ".bindPose"))
        for source, export in joints.items()
    }
    meshes = {}
    for prepared in result.prepared_meshes:
        source_uuid = cmds.getAttr(
            prepared + "." + reference_mesh.REFERENCE_MESH_SOURCE_UUID_ATTR
        )
        skin = (cmds.ls(cmds.listHistory(prepared) or [], type="skinCluster") or [""])[0]
        weights = reference_mesh._skin_weight_data(skin, prepared)
        logical = character_export._skin_influence_indices(skin)
        meshes[source_uuid] = {
            "matrix": matrix(cmds.xform(prepared, q=True, ws=True, matrix=True)),
            "geom": matrix(cmds.getAttr(skin + ".geomMatrix")),
            "bindPre": tuple(
                sorted(
                    (
                        clip_manager.node_uuid(influence),
                        matrix(cmds.getAttr(f"{skin}.bindPreMatrix[{logical[influence]}]")),
                    )
                    for influence in logical
                )
            ),
            "influences": tuple(
                clip_manager.node_uuid(node) for node in weights["influences"]
            ),
            "weights": tuple(round(float(value), 10) for value in weights["weights"]),
        }
    return bind_pose, meshes


baseline = None
for time in (-1, 40, 90, 5000):
    cmds.currentTime(time)
    cmds.playbackOptions(minTime=7, maxTime=777)
    cmds.select(character, replace=True)
    result = reference_mesh.prepare_character(character)
    assert result.reference_validation.passed
    assert result.reference_validation.max_influence_reference_matrix_error <= 5.0e-5
    assert result.reference_validation.max_non_influence_reference_matrix_error <= 5.0e-5
    assert float(cmds.currentTime(q=True)) == float(time)
    assert cmds.playbackOptions(q=True, minTime=True) == 7
    assert cmds.playbackOptions(q=True, maxTime=True) == 777
    assert cmds.ls(selection=True, long=True) == cmds.ls(character, long=True)
    current = snapshot(result)
    if baseline is None:
        baseline = current
    else:
        assert current == baseline

print("MOTIONMAKER_EXTENDED_REFERENCE_FRAME_INDEPENDENCE_OK")
