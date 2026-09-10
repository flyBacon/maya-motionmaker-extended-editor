"""Disposable MotionMaker canine jump-root forensic probe.

The script is deliberately independent from ``motionmaker_extended`` production
modules.  It creates unsaved standard-canine scenes, generates controlled flat
and elevated-path fixtures, and writes frame-by-frame CSV plus JSON evidence.

Run with Maya 2027 mayapy, for example::

    mayapy experiments/jump_root_forensic_probe.py \
        --output /tmp/mme_jump_root_forensic

No Maya installation file or production project module is modified.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import traceback

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


START = 1
END = 180
FPS = 24
DEFAULT_JUMP_START = 70
DEFAULT_JUMP_END = 110

CASES = (
    {
        "name": "flat_no_jump",
        "jump": False,
        "distance": 450.0,
        "path_y_end": 0.0,
    },
    {
        "name": "flat_jump",
        "jump": True,
        "distance": 450.0,
        "path_y_end": 0.0,
    },
    {
        "name": "flat_jump_slow",
        "jump": True,
        "distance": 260.0,
        "path_y_end": 0.0,
    },
    {
        "name": "flat_jump_fast",
        "jump": True,
        "distance": 700.0,
        "path_y_end": 0.0,
    },
    {
        "name": "flat_jump_short_tag",
        "jump": True,
        "distance": 450.0,
        "path_y_end": 0.0,
        "jump_start": 80,
        "jump_end": 100,
    },
    {
        "name": "flat_jump_long_tag",
        "jump": True,
        "distance": 450.0,
        "path_y_end": 0.0,
        "jump_start": 60,
        "jump_end": 120,
    },
    {
        "name": "elevated_no_jump",
        "jump": False,
        "distance": 450.0,
        "path_y_end": 36.0,
    },
    {
        "name": "elevated_jump",
        "jump": True,
        "distance": 450.0,
        "path_y_end": 36.0,
    },
    {
        "name": "offset_ground_no_jump",
        "jump": False,
        "distance": 450.0,
        "path_y_start": 30.0,
        "path_y_end": 30.0,
    },
    {
        "name": "offset_ground_jump",
        "jump": True,
        "distance": 450.0,
        "path_y_start": 30.0,
        "path_y_end": 30.0,
    },
    {
        "name": "plateau_no_jump",
        "jump": False,
        "distance": 450.0,
        "path_y_end": 30.0,
        "path_points": (
            (START, (0.0, 0.0, 0.0)),
            (60, (0.0, 30.0, 150.0)),
            (END, (0.0, 30.0, 450.0)),
        ),
    },
    {
        "name": "plateau_jump",
        "jump": True,
        "distance": 450.0,
        "path_y_end": 30.0,
        "jump_start": 90,
        "jump_end": 130,
        "path_points": (
            (START, (0.0, 0.0, 0.0)),
            (60, (0.0, 30.0, 150.0)),
            (END, (0.0, 30.0, 450.0)),
        ),
    },
)


def _long(node):
    return (cmds.ls(node, long=True) or [node])[0] if node else ""


def _basename(node):
    return node.rsplit("|", 1)[-1].rsplit(":", 1)[-1] if node else ""


def _shape(transform, node_type):
    return next(
        (
            node
            for node in (cmds.listRelatives(transform, shapes=True, fullPath=True) or [])
            if cmds.nodeType(node) == node_type
        ),
        "",
    )


def _namespaced(namespace, basename):
    return (cmds.ls(f"{namespace}:{basename}", long=True) or [""])[0]


def _world_xyz(node):
    if not node or not cmds.objExists(node):
        return [None, None, None]
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, translation=True)]


def _world_rotation(node):
    if not node or not cmds.objExists(node):
        return [None, None, None]
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, rotation=True)]


def _local_xyz(node, prefix):
    values = []
    for axis in "XYZ":
        try:
            values.append(float(cmds.getAttr(f"{node}.{prefix}{axis}")))
        except (RuntimeError, TypeError, ValueError):
            values.append(None)
    return values


def _scalar(plug):
    try:
        value = cmds.getAttr(plug)
    except (RuntimeError, TypeError, ValueError):
        return None
    if isinstance(value, (list, tuple)) and len(value) == 1:
        value = value[0]
    if isinstance(value, (list, tuple)):
        return [float(item) for item in value]
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _vec3(node, attr):
    result = _scalar(f"{node}.{attr}")
    if isinstance(result, list) and len(result) >= 3:
        return result[:3]
    children = cmds.attributeQuery(attr, node=node, listChildren=True) or []
    if len(children) >= 3:
        return [_scalar(f"{node}.{child}") for child in children[:3]]
    return [None, None, None]


def _multi_values(node, attr):
    try:
        indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    except RuntimeError:
        return [], []
    return list(indices), [_scalar(f"{node}.{attr}[{index}]") for index in indices]


def _average_points(nodes):
    points = [_world_xyz(node) for node in nodes if node and cmds.objExists(node)]
    points = [point for point in points if point[0] is not None]
    if not points:
        return [None, None, None]
    return [sum(point[axis] for point in points) / len(points) for axis in range(3)]


def _set_free_mode(generator):
    enum = cmds.attributeQuery("pathFollowMode", node=generator, listEnum=True) or []
    labels = enum[0].split(":") if enum else []
    for index, label in enumerate(labels):
        if "free" in label.lower():
            cmds.setAttr(generator + ".pathFollowMode", index)
            return {"labels": labels, "index": index, "label": label}
    return {
        "labels": labels,
        "index": cmds.getAttr(generator + ".pathFollowMode"),
        "label": "unidentified",
    }


def _key_path(path, path_shape, distance, path_y_start, path_y_end, path_points=None):
    points = path_points or (
        (START, (0.0, float(path_y_start), 0.0)),
        (END, (0.0, float(path_y_end), float(distance))),
    )
    for frame, xyz in points:
        for axis, value in zip("XYZ", xyz):
            cmds.setKeyframe(path, attribute="translate" + axis, time=frame, value=value)
    cmds.keyTangent(path, time=(START, END), inTangentType="linear", outTangentType="linear")
    cmds.setAttr(path_shape + ".alignment", 1.0)
    cmds.setAttr(path_shape + ".orientation", 0.0)


def _leaf_joint(start_joint):
    descendants = cmds.listRelatives(
        start_joint, allDescendents=True, fullPath=True, type="joint"
    ) or []
    leaves = [
        joint
        for joint in descendants
        if not (cmds.listRelatives(joint, children=True, fullPath=True, type="joint") or [])
    ]
    if not leaves:
        return start_joint
    return max(leaves, key=lambda joint: joint.count("|"))


def _contact_helpers(character):
    result = []
    candidates = cmds.listRelatives(character, allDescendents=True, fullPath=True) or []
    for transform in candidates:
        if cmds.nodeType(transform) != "transform":
            continue
        shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
        locator_shapes = [shape for shape in shapes if cmds.nodeType(shape) == "locator"]
        if not locator_shapes or "contact" not in _basename(transform).lower():
            continue
        parent = (cmds.listRelatives(transform, parent=True, fullPath=True) or [""])[0]
        result.append(
            {
                "transform": _long(transform),
                "basename": _basename(transform),
                "shapes": [_long(shape) for shape in locator_shapes],
                "parent": _long(parent),
                "parentBasename": _basename(parent),
                "keyCount": int(cmds.keyframe(transform, query=True, keyframeCount=True) or 0),
                "incoming": cmds.listConnections(
                    transform, source=True, destination=False, plugs=True
                )
                or [],
            }
        )
    return sorted(result, key=lambda item: item["basename"])


def _attribute_inventory(node, terms):
    inventory = []
    for attr in cmds.listAttr(node) or []:
        if not any(term in attr.lower() for term in terms):
            continue
        plug = f"{node}.{attr}"
        try:
            attr_type = cmds.getAttr(plug, type=True)
        except (RuntimeError, ValueError):
            attr_type = ""
        try:
            keyable = bool(cmds.getAttr(plug, keyable=True))
        except (RuntimeError, ValueError):
            keyable = False
        try:
            incoming = cmds.listConnections(
                plug, source=True, destination=False, plugs=True
            ) or []
            outgoing = cmds.listConnections(
                plug, source=False, destination=True, plugs=True
            ) or []
        except (RuntimeError, ValueError):
            incoming = []
            outgoing = []
        inventory.append(
            {
                "attribute": attr,
                "type": attr_type,
                "keyable": keyable,
                "incoming": incoming,
                "outgoing": outgoing,
            }
        )
    return inventory


def _create_case(config):
    case_name = config["name"]
    namespace = "mme_" + case_name
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization = cmds.motionMaker(generator, avs=True)[0]
    path_shape = _shape(path, "momaPathLocator")
    visualization_shape = _shape(visualization, "momaVisualization")
    _key_path(
        path,
        path_shape,
        config["distance"],
        config.get("path_y_start", 0.0),
        config["path_y_end"],
        config.get("path_points"),
    )
    free_mode = _set_free_mode(generator)

    from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface

    action_ifc = node_interface.NodeInterface(action)
    group_index = action_ifc.getActionGroupIndex("movement")
    tags = action_ifc.getActionTagNames(group_index)
    default_index = tags.index("default")
    jump_index = tags.index("jump")
    jump_start = int(config.get("jump_start", DEFAULT_JUMP_START))
    jump_end = int(config.get("jump_end", DEFAULT_JUMP_END))
    keys = [node_interface.ActionKey(START, default_index)]
    if config["jump"]:
        keys.extend(
            (
                node_interface.ActionKey(jump_start, jump_index),
                node_interface.ActionKey(jump_end, default_index),
            )
        )
    action_ifc.setKeyList(group_index, keys)
    old_ranges = [index for index, _value in (action_ifc.getTimeRangeItems() or [])]
    if old_ranges:
        action_ifc.removeTimeRanges(old_ranges)
    action_ifc.setTimeRange(START, END, 0)

    generation_error = ""
    generation_result = None
    try:
        generation_result = cmds.motionMaker(
            generator,
            generate=True,
            actionStyleIndex=0,
            startFrame=START,
            endFrame=END,
        )
    except Exception as exc:
        generation_error = f"{exc}\n{traceback.format_exc()}"

    from maya.plugin.motionMaker.nodes.momacharacter import node_interface as character_interface

    char_ifc = character_interface.NodeInterface(character)
    gait_joints = [_long(node) for node in (char_ifc.getGaitingJoints() or [])]
    across_joints = [_long(node) for node in (char_ifc.getAcrossPairJoints() or [])]
    generated_joints = [_long(node) for node in (cmds.motionMaker(character, info="joint_nodes") or [])]
    all_joints = sorted(
        [_long(node) for node in (cmds.listRelatives(character, allDescendents=True, fullPath=True, type="joint") or [])],
        key=lambda node: (node.count("|"), node),
    )
    helpers = _contact_helpers(character)

    body = {
        "pelvis": _namespaced(namespace, "c_pelvis"),
        "spine": _namespaced(namespace, "c_spine_03"),
        "chest": _namespaced(namespace, "c_chest_01")
        or _namespaced(namespace, "c_spine_06"),
        "neck": _namespaced(namespace, "c_neck_01"),
        "head": _namespaced(namespace, "c_head_01"),
        "leftHip": _namespaced(namespace, "l_hip"),
        "rightHip": _namespaced(namespace, "r_hip"),
        "leftShoulder": _namespaced(namespace, "l_shoulder"),
        "rightShoulder": _namespaced(namespace, "r_shoulder"),
    }
    torso_nodes = [
        body[key]
        for key in ("leftHip", "rightHip", "leftShoulder", "rightShoulder")
        if body[key]
    ]
    hip_nodes = [body[key] for key in ("leftHip", "rightHip") if body[key]]
    paw_terminal_joints = [_leaf_joint(joint) for joint in gait_joints]
    contact_indices, _unused = _multi_values(visualization_shape, "contactData")
    path_indices, _unused = _multi_values(visualization_shape, "pathData")

    metadata = {
        "case": dict(config),
        "fps": FPS,
        "generationRange": [START, END],
        "jumpTagKeyRange": [jump_start, jump_end] if config["jump"] else None,
        "jumpTagIntervalSemantics": "jump key at start; default key at end, therefore [start,end)",
        "nodes": {
            "character": _long(character),
            "generator": _long(generator),
            "path": _long(path),
            "pathShape": _long(path_shape),
            "action": _long(action),
            "visualization": _long(visualization),
            "visualizationShape": _long(visualization_shape),
        },
        "uuids": {
            name: (cmds.ls(node, uuid=True) or [""])[0]
            for name, node in (
                ("character", character),
                ("generator", generator),
                ("path", path),
                ("action", action),
                ("visualization", visualization),
            )
        },
        "freeMode": free_mode,
        "movementTags": tags,
        "storedActionKeys": [
            {"time": key.time, "tagIndex": key.tag, "tagName": tags[key.tag]}
            for key in action_ifc.getKeyList(group_index)
        ],
        "activeWindows": action_ifc.getTimeRangeItems(),
        "generationResult": generation_result,
        "generationError": generation_error,
        "generatedJoints": generated_joints,
        "allJoints": all_joints,
        "gaitJoints": gait_joints,
        "pawTerminalJoints": paw_terminal_joints,
        "acrossJoints": across_joints,
        "bodyNodes": body,
        "contactHelpers": helpers,
        "contactDataIndices": contact_indices,
        "pathDataIndices": path_indices,
        "visualizationVersions": {
            "pathDataVersion": _scalar(visualization_shape + ".pathDataVersion"),
            "contactDataVersion": _scalar(visualization_shape + ".contactDataVersion"),
        },
        "visualizationAttributeInventory": _attribute_inventory(
            visualization_shape,
            ("path", "contact", "target", "closest", "future", "time", "distance", "root", "phase", "jump"),
        ),
        "actionAttributeInventory": _attribute_inventory(
            action,
            ("action", "tag", "key", "range", "phase", "jump", "time"),
        ),
    }

    rows = []
    helper_nodes = [item["transform"] for item in helpers]
    for frame in range(START, END + 1):
        cmds.currentTime(frame, edit=True)
        vis_world = _world_xyz(visualization)
        vis_rotation = _world_rotation(visualization)
        vis_local_t = _local_xyz(visualization, "translate")
        vis_local_r = _local_xyz(visualization, "rotate")
        path_world = _world_xyz(path)
        pelvis = _world_xyz(body["pelvis"])
        chest = _world_xyz(body["chest"])
        head = _world_xyz(body["head"])
        hip_center = _average_points(hip_nodes)
        torso_center = _average_points(torso_nodes)
        gait_center = _average_points(gait_joints)
        gait_positions = [_world_xyz(node) for node in gait_joints]
        terminal_positions = [_world_xyz(node) for node in paw_terminal_joints]
        helper_positions = [_world_xyz(node) for node in helper_nodes]
        front_gait = [
            position
            for node, position in zip(gait_joints, gait_positions)
            if "hand" in _basename(node).lower()
        ]
        rear_gait = [
            position
            for node, position in zip(gait_joints, gait_positions)
            if "foot" in _basename(node).lower()
        ]
        contact_indices_now, contact_values = _multi_values(visualization_shape, "contactData")
        path_indices_now, path_values = _multi_values(visualization_shape, "pathData")
        closest = _vec3(visualization_shape, "closestPathPoint")
        target = _vec3(visualization_shape, "targetPathPoint")
        future = _vec3(visualization_shape, "futurePathPoint")

        def average_y(points):
            values = [point[1] for point in points if point and point[1] is not None]
            return sum(values) / len(values) if values else None

        def summary_y(points, fn):
            values = [point[1] for point in points if point and point[1] is not None]
            return fn(values) if values else None

        row = {
            "frame": frame,
            "jump_tag_active": int(bool(config["jump"] and jump_start <= frame < jump_end)),
            "active_window": 1,
            "path_x": path_world[0],
            "path_y": path_world[1],
            "path_z": path_world[2],
            "visualization_x": vis_world[0],
            "visualization_y": vis_world[1],
            "visualization_z": vis_world[2],
            "visualization_rx": vis_rotation[0],
            "visualization_ry": vis_rotation[1],
            "visualization_rz": vis_rotation[2],
            "visualization_local_tx": vis_local_t[0],
            "visualization_local_ty": vis_local_t[1],
            "visualization_local_tz": vis_local_t[2],
            "visualization_local_rx": vis_local_r[0],
            "visualization_local_ry": vis_local_r[1],
            "visualization_local_rz": vis_local_r[2],
            "target_path_y": target[1],
            "closest_path_y": closest[1],
            "future_path_y": future[1],
            "path_distance": _scalar(visualization_shape + ".pathDistance"),
            "time_offset": _scalar(visualization_shape + ".timeOffset"),
            "pelvis_y": pelvis[1],
            "pelvis_residual_y": pelvis[1] - vis_world[1],
            "chest_y": chest[1],
            "chest_residual_y": chest[1] - vis_world[1] if chest[1] is not None else None,
            "head_y": head[1],
            "head_residual_y": head[1] - vis_world[1] if head[1] is not None else None,
            "hip_center_y": hip_center[1],
            "hip_center_residual_y": hip_center[1] - vis_world[1] if hip_center[1] is not None else None,
            "torso_center_y": torso_center[1],
            "torso_center_residual_y": torso_center[1] - vis_world[1] if torso_center[1] is not None else None,
            "gait_centroid_y": gait_center[1],
            "gait_centroid_residual_y": gait_center[1] - vis_world[1] if gait_center[1] is not None else None,
            "front_gait_avg_y": average_y(front_gait),
            "rear_gait_avg_y": average_y(rear_gait),
            "all_gait_avg_y": average_y(gait_positions),
            "all_gait_min_y": summary_y(gait_positions, min),
            "all_gait_max_y": summary_y(gait_positions, max),
            "all_terminal_avg_y": average_y(terminal_positions),
            "all_terminal_min_y": summary_y(terminal_positions, min),
            "all_terminal_max_y": summary_y(terminal_positions, max),
            "all_helper_avg_y": average_y(helper_positions),
            "all_helper_min_y": summary_y(helper_positions, min),
            "all_helper_max_y": summary_y(helper_positions, max),
            "path_data_min": min(path_values) if path_values else None,
            "path_data_max": max(path_values) if path_values else None,
        }
        for index, node in enumerate(gait_joints):
            row[f"gait_{index:02d}_{_basename(node)}_y"] = gait_positions[index][1]
        for index, node in enumerate(paw_terminal_joints):
            row[f"terminal_{index:02d}_{_basename(node)}_y"] = terminal_positions[index][1]
        for index, helper in enumerate(helpers):
            row[f"helper_{index:02d}_{helper['basename']}_y"] = helper_positions[index][1]
        for index, value in zip(contact_indices_now, contact_values):
            row[f"contact_data_{index:03d}"] = value
        rows.append(row)

    return metadata, rows


def _write_csv(path, rows):
    fieldnames = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _compact_summary(metadata, rows):
    def numeric_values(key):
        return [float(row[key]) for row in rows if row.get(key) is not None]

    def value_range(key):
        values = numeric_values(key)
        return [min(values), max(values)] if values else None

    return {
        "case": metadata["case"],
        "generationError": metadata["generationError"],
        "movementTags": metadata["movementTags"],
        "storedActionKeys": metadata["storedActionKeys"],
        "contactDataCount": len(metadata["contactDataIndices"]),
        "pathDataCount": len(metadata["pathDataIndices"]),
        "contactHelperCount": len(metadata["contactHelpers"]),
        "visualizationYRange": value_range("visualization_y"),
        "closestPathYRange": value_range("closest_path_y"),
        "pelvisResidualRange": value_range("pelvis_residual_y"),
        "torsoCenterResidualRange": value_range("torso_center_residual_y"),
        "gaitCentroidResidualRange": value_range("gait_centroid_residual_y"),
        "allHelperMinYRange": value_range("all_helper_min_y"),
    }


def run(output_directory):
    cmds.loadPlugin("motionMaker", quiet=True)
    os.makedirs(output_directory, exist_ok=True)
    summary = {
        "probeVersion": 1,
        "mayaVersion": cmds.about(version=True),
        "fps": FPS,
        "frameRange": [START, END],
        "cases": [],
    }
    for config in CASES:
        cmds.file(new=True, force=True)
        cmds.currentUnit(time="film")
        metadata, rows = _create_case(config)
        case_name = config["name"]
        with open(
            os.path.join(output_directory, case_name + ".json"),
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(metadata, handle, indent=2, sort_keys=True)
        _write_csv(os.path.join(output_directory, case_name + ".csv"), rows)
        compact = _compact_summary(metadata, rows)
        summary["cases"].append(compact)
        print(json.dumps(compact, indent=2, sort_keys=True))
    with open(os.path.join(output_directory, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
    cmds.file(new=True, force=True)
    print("Jump forensic output:", output_directory)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=os.path.join(os.path.dirname(__file__), "output", "jump_root_forensic"),
    )
    arguments = parser.parse_args()
    run(os.path.abspath(arguments.output))
