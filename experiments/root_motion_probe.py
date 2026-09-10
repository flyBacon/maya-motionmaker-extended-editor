"""Disposable Maya 2027 MotionMaker root-motion investigation.

Run with Maya's mayapy.  The script only creates an in-memory scene and emits a
JSON report; it never imports or mutates the production package.
"""

from __future__ import annotations

import json
import math
import os
import sys
import traceback

import maya.standalone


maya.standalone.initialize()

import maya.api.OpenMaya as om
import maya.cmds as cmds


FRAMES = (1, 25, 36, 60, 85, 96, 120)
PATH_ATTRS = (
    "alignment",
    "orientation",
    "speedRamp",
    "pathSnapMaxDistance",
    "pathSnapMaxDistanceCorrection",
    "pathSnapMaxTimeOffset",
    "pathSnapMaxTimeOffsetCorrection",
)
VIS_ATTRS = (
    "timeOffset",
    "pathDistance",
    "targetPathPoint",
    "closestPathPoint",
    "futurePathPoint",
    "pathDataVersion",
    "contactDataVersion",
    "pathData",
    "contactData",
)


def _jsonable(value):
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return str(value)
    return value


def _long(node):
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else node


def _shape(node, node_type=None):
    if cmds.nodeType(node) != "transform":
        return _long(node)
    shapes = cmds.listRelatives(node, shapes=True, fullPath=True) or []
    if node_type:
        shapes = [shape for shape in shapes if cmds.nodeType(shape) == node_type]
    return shapes[0] if shapes else ""


def _attr_info(node, name):
    plug_name = f"{node}.{name}"
    if not cmds.objExists(plug_name):
        return {"missing": True}

    selection = om.MSelectionList()
    selection.add(node)
    dep = om.MFnDependencyNode(selection.getDependNode(0))
    attr_obj = dep.attribute(name)
    fn = om.MFnAttribute(attr_obj)
    info = {
        "longName": fn.name,
        "shortName": fn.shortName,
        "apiType": attr_obj.apiTypeStr,
        "readable": fn.readable,
        "writable": fn.writable,
        "storable": fn.storable,
        "keyable": fn.keyable,
        "channelBox": fn.channelBox,
        "connectable": fn.connectable,
        "cached": fn.cached,
        "array": fn.array,
        "hidden": fn.hidden,
        "dynamic": fn.dynamic,
        "worldSpace": fn.worldSpace,
        "affectsWorldSpace": fn.affectsWorldSpace,
        "parent": "",
        "children": [],
        "mayaType": cmds.getAttr(plug_name, type=True),
        "settable": bool(cmds.getAttr(plug_name, settable=True)),
        "locked": bool(cmds.getAttr(plug_name, lock=True)),
        "incoming": cmds.listConnections(
            plug_name, source=True, destination=False, plugs=True, connections=True
        )
        or [],
        "outgoing": cmds.listConnections(
            plug_name, source=False, destination=True, plugs=True, connections=True
        )
        or [],
    }
    parent = cmds.attributeQuery(name, node=node, listParent=True) or []
    children = cmds.attributeQuery(name, node=node, listChildren=True) or []
    info["parent"] = parent[0] if parent else ""
    info["children"] = children
    for query_name, flag in (
        ("default", "listDefault"),
        ("minimum", "minimum"),
        ("maximum", "maximum"),
        ("softMinimum", "softMin"),
        ("softMaximum", "softMax"),
    ):
        try:
            result = cmds.attributeQuery(name, node=node, **{flag: True})
            if result not in (None, []):
                info[query_name] = result
        except (RuntimeError, TypeError):
            pass
    if cmds.attributeQuery(name, node=node, enum=True):
        info["enum"] = cmds.attributeQuery(name, node=node, listEnum=True) or []
    try:
        if not fn.array:
            info["value"] = cmds.getAttr(plug_name)
        else:
            info["multiIndices"] = cmds.getAttr(plug_name, multiIndices=True) or []
    except RuntimeError as exc:
        info["valueError"] = str(exc)
    return info


def _interesting_attrs(node):
    terms = (
        "trajectory",
        "path",
        "velocity",
        "speed",
        "root",
        "offset",
        "correction",
        "phase",
        "progress",
        "position",
        "direction",
        "orientation",
        "facing",
        "future",
        "past",
        "history",
        "sample",
        "snap",
    )
    return sorted(
        attr
        for attr in (cmds.listAttr(node) or [])
        if any(term in attr.lower() for term in terms)
    )


def _world_position(node, frame):
    cmds.currentTime(frame, edit=True)
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, translation=True)]


def _world_matrix(node, frame):
    cmds.currentTime(frame, edit=True)
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, matrix=True)]


def _sample_plug(plug, frames=FRAMES):
    result = {}
    for frame in frames:
        cmds.currentTime(frame, edit=True)
        try:
            result[str(frame)] = _jsonable(cmds.getAttr(plug))
        except RuntimeError as exc:
            result[str(frame)] = {"error": str(exc)}
    return result


def _sample_node(node, attrs):
    samples = {}
    for attr in attrs:
        plug = f"{node}.{attr}"
        if cmds.objExists(plug):
            samples[attr] = {
                "values": _sample_plug(plug),
                "keyTimes": cmds.keyframe(plug, query=True, timeChange=True) or [],
                "incoming": cmds.listConnections(
                    plug, source=True, destination=False, plugs=True, connections=True
                )
                or [],
            }
    return samples


def _node_inventory(node):
    return {
        "node": _long(node),
        "type": cmds.nodeType(node),
        "interestingAttrs": _interesting_attrs(node),
        "connections": cmds.listConnections(
            node, source=True, destination=True, plugs=True, connections=True
        )
        or [],
    }


def _key_path(path_transform, path_shape):
    positions = {
        1: (0.0, 0.0, 0.0),
        25: (0.0, 0.0, 55.0),
        60: (20.0, 18.0, 145.0),
        96: (85.0, 4.0, 245.0),
        120: (145.0, 0.0, 300.0),
    }
    for frame, position in positions.items():
        cmds.setKeyframe(path_transform, attribute="translateX", time=frame, value=position[0])
        cmds.setKeyframe(path_transform, attribute="translateY", time=frame, value=position[1])
        cmds.setKeyframe(path_transform, attribute="translateZ", time=frame, value=position[2])
    for frame, orientation in ((1, 0.0), (60, 20.0), (120, 70.0)):
        cmds.setKeyframe(path_shape, attribute="orientation", time=frame, value=orientation)


def _set_free_mode(generator):
    plug = f"{generator}.pathFollowMode"
    enum_text = cmds.attributeQuery("pathFollowMode", node=generator, listEnum=True) or []
    labels = enum_text[0].split(":") if enum_text else []
    for index, label in enumerate(labels):
        if "free" in label.lower():
            cmds.setAttr(plug, index)
            return {"labels": labels, "selected": index, "label": label}
    return {"labels": labels, "selected": cmds.getAttr(plug), "label": "unknown"}


def _body_center(nodes, frame):
    points = [_world_position(node, frame) for node in nodes if node and cmds.objExists(node)]
    if not points:
        return []
    return [sum(point[axis] for point in points) / len(points) for axis in range(3)]


def _find_namespaced(namespace, names):
    found = []
    for name in names:
        candidates = cmds.ls(f"{namespace}:{name}", long=True) or []
        if candidates:
            found.append(candidates[0])
    return found


def _capture_clip_scope(character, generator, joint_nodes, joint_plugs):
    result = {
        "characterInJointNodes": _long(character) in {_long(node) for node in joint_nodes},
        "jointNodeCount": len(joint_nodes),
        "jointPlugCount": len(joint_plugs),
        "jointNodes": [_long(node) for node in joint_nodes],
        "jointPlugsHead": joint_plugs[:30],
    }
    path = (cmds.listConnections(f"{generator}.pathController", source=True, destination=False) or [""])[0]
    non_joint_plugs = [f"{character}.translateX"]
    if path:
        non_joint_plugs.append(f"{path}.translateX")
    visualization = (
        cmds.listConnections(f"{generator}.visualization", source=True, destination=False) or [""]
    )[0]
    if visualization:
        non_joint_plugs.extend(
            (f"{visualization}.translateX", f"{visualization}.rotateY")
        )
    result["nonJointKeyTimesBeforeCopy"] = {
        plug: cmds.keyframe(plug, query=True, timeChange=True) or [] for plug in non_joint_plugs
    }
    try:
        result["copyResult"] = cmds.motionMaker(generator, startFrame=25, endFrame=36, clip="copy")
        result["validClip"] = cmds.motionMaker(generator, info="valid_clip")
        before_non_joint = {
            plug: cmds.keyframe(plug, query=True, timeChange=True) or []
            for plug in non_joint_plugs
        }
        sample_joint_plug = joint_plugs[0] if joint_plugs else ""
        before_joint = (
            cmds.keyframe(sample_joint_plug, query=True, timeChange=True) or []
            if sample_joint_plug
            else []
        )
        cmds.currentTime(110)
        result["pasteResult"] = cmds.motionMaker(generator, clip="paste:front:single")
        result["nonJointKeysChangedByPaste"] = {
            plug: (cmds.keyframe(plug, query=True, timeChange=True) or []) != before_non_joint[plug]
            for plug in non_joint_plugs
        }
        result["sampleJointPlug"] = sample_joint_plug
        after_joint = (
            cmds.keyframe(sample_joint_plug, query=True, timeChange=True) or []
            if sample_joint_plug
            else []
        )
        result["sampleJointNewKeyTimes"] = sorted(set(after_joint) - set(before_joint))
    except RuntimeError as exc:
        result["copyError"] = str(exc)
    return result


def run():
    report = {"probeVersion": 1, "errors": []}
    cmds.loadPlugin("motionMaker", quiet=True)
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    namespace = "root_motion_probe"
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path_transform = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization = cmds.motionMaker(generator, avs=True)[0]

    character = _long(character)
    generator = _long(generator)
    path_transform = _long(path_transform)
    path_shape = _shape(path_transform, "momaPathLocator")
    visualization = _long(visualization)
    visualization_shape = _shape(visualization, "momaVisualization") or visualization

    report["nodes"] = {
        "character": character,
        "generator": generator,
        "pathTransform": path_transform,
        "pathShape": path_shape,
        "action": _long(action),
        "visualization": visualization,
        "visualizationShape": visualization_shape,
    }
    report["freeMode"] = _set_free_mode(generator)
    _key_path(path_transform, path_shape)

    report["pathAttributesBefore"] = {
        attr: _attr_info(path_shape, attr) for attr in PATH_ATTRS
    }
    report["visualizationAttributesBefore"] = {
        attr: _attr_info(visualization_shape, attr) for attr in VIS_ATTRS
    }
    report["inventoryBefore"] = {
        key: _node_inventory(node)
        for key, node in (
            ("character", character),
            ("generator", generator),
            ("pathShape", path_shape),
            ("visualizationShape", visualization_shape),
        )
    }

    # Give the action an explicit Active Window over the output range.
    from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as action_interface

    action_ifc = action_interface.NodeInterface(action)
    existing = [item[0] for item in (action_ifc.getTimeRangeItems() or [])]
    if existing:
        action_ifc.removeTimeRanges(existing)
    action_ifc.setTimeRange(25, 96, 4)

    path_before = _sample_node(path_shape, PATH_ATTRS)
    vis_before = _sample_node(visualization_shape, VIS_ATTRS)
    try:
        report["generationResult"] = cmds.motionMaker(
            generator, generate=True, actionStyleIndex=0, startFrame=25, endFrame=96
        )
    except Exception as exc:  # emit the rest of the diagnostic even if generation fails
        report["errors"].append({"generation": str(exc), "traceback": traceback.format_exc()})

    report["pathAttributesAfter"] = {
        attr: _attr_info(path_shape, attr) for attr in PATH_ATTRS
    }
    report["visualizationAttributesAfter"] = {
        attr: _attr_info(visualization_shape, attr) for attr in VIS_ATTRS
    }
    report["pathSamplesBefore"] = path_before
    report["pathSamplesAfter"] = _sample_node(path_shape, PATH_ATTRS)
    report["visualizationSamplesBefore"] = vis_before
    report["visualizationSamplesAfter"] = _sample_node(visualization_shape, VIS_ATTRS)
    report["visualizationTransformSamples"] = {
        "translate": {
            "values": {
                str(frame): _world_position(visualization, frame) for frame in FRAMES
            },
            "keyTimes": {
                attr: cmds.keyframe(f"{visualization}.{attr}", query=True, timeChange=True) or []
                for attr in ("translateX", "translateY", "translateZ")
            },
        },
        "rotateKeyTimes": {
            attr: cmds.keyframe(f"{visualization}.{attr}", query=True, timeChange=True) or []
            for attr in ("rotateX", "rotateY", "rotateZ")
        },
    }

    joint_nodes = cmds.motionMaker(character, info="joint_nodes") or []
    joint_plugs = cmds.motionMaker(character, info="joint_plugs") or []
    report["clipScope"] = _capture_clip_scope(character, generator, joint_nodes, joint_plugs)

    body_nodes = _find_namespaced(
        namespace,
        (
            "c_pelvis",
            "c_spine_01",
            "c_spine_02",
            "c_spine_03",
            "c_chest_01",
            "l_hip",
            "r_hip",
            "l_shoulder",
            "r_shoulder",
            "l_foot_01",
            "r_foot_01",
            "l_hand_01",
            "r_hand_01",
        ),
    )
    report["bodyNodes"] = body_nodes
    report["frameSamples"] = {}
    for frame in FRAMES:
        sample = {
            "characterPosition": _world_position(character, frame),
            "characterMatrix": _world_matrix(character, frame),
            "pathPosition": _world_position(path_transform, frame),
            "pathMatrix": _world_matrix(path_transform, frame),
            "visualizationPosition": _world_position(visualization, frame),
            "visualizationMatrix": _world_matrix(visualization, frame),
            "bodyCenter": _body_center(body_nodes, frame),
            "joints": {node: _world_position(node, frame) for node in body_nodes},
        }
        for attr in (
            "timeOffset",
            "pathDistance",
            "targetPathPoint",
            "closestPathPoint",
            "futurePathPoint",
        ):
            plug = f"{visualization_shape}.{attr}"
            if cmds.objExists(plug):
                try:
                    sample[f"visualization.{attr}"] = _jsonable(cmds.getAttr(plug))
                except RuntimeError as exc:
                    sample[f"visualization.{attr}"] = {"error": str(exc)}
        report["frameSamples"][str(frame)] = sample

    # Reference-pose spatial inventory: evaluate frame 1 before generated output begins.
    report["referenceSpatialRelationshipsAtFrame1"] = report["frameSamples"]["1"]
    print("ROOT_MOTION_PROBE_JSON_BEGIN")
    print(json.dumps(_jsonable(report), indent=2, sort_keys=True))
    print("ROOT_MOTION_PROBE_JSON_END")


if __name__ == "__main__":
    try:
        run()
    finally:
        try:
            maya.standalone.uninitialize()
        except Exception:
            pass
