"""Minimal disposable validation of the canine ``jump`` Action Tag.

This probe intentionally imports no ``motionmaker_extended`` production module.
It creates an unsaved scene, applies ``default -> jump -> default`` action keys,
generates one straight flat-path clip, and prints a compact JSON summary.
"""

from __future__ import annotations

import json

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


START = 1
END = 180
JUMP_START = 70
JUMP_END = 110


def _long(node):
    return (cmds.ls(node, long=True) or [node])[0]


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


def _world_y(node, frame):
    cmds.currentTime(frame, edit=True)
    return float(cmds.xform(node, query=True, worldSpace=True, translation=True)[1])


def _set_free_mode(generator):
    enum = cmds.attributeQuery("pathFollowMode", node=generator, listEnum=True) or []
    labels = enum[0].split(":") if enum else []
    for index, label in enumerate(labels):
        if "free" in label.lower():
            cmds.setAttr(generator + ".pathFollowMode", index)
            return label
    return ""


def run():
    cmds.loadPlugin("motionMaker", quiet=True)
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")

    namespace = "mme_jump_min"
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization = cmds.motionMaker(generator, avs=True)[0]
    path_shape = _shape(path, "momaPathLocator")

    for frame, z_value in ((START, 0.0), (END, 450.0)):
        cmds.setKeyframe(path, attribute="translateX", time=frame, value=0.0)
        cmds.setKeyframe(path, attribute="translateY", time=frame, value=0.0)
        cmds.setKeyframe(path, attribute="translateZ", time=frame, value=z_value)
    cmds.keyTangent(path, time=(START, END), inTangentType="linear", outTangentType="linear")
    cmds.setAttr(path_shape + ".alignment", 1.0)
    cmds.setAttr(path_shape + ".orientation", 0.0)
    free_mode = _set_free_mode(generator)

    from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface

    interface = node_interface.NodeInterface(action)
    groups = interface.getActionGroups()
    group_index = interface.getActionGroupIndex("movement")
    tags = interface.getActionTagNames(group_index)
    default_index = tags.index("default")
    jump_index = tags.index("jump")
    interface.setKeyList(
        group_index,
        [
            node_interface.ActionKey(START, default_index),
            node_interface.ActionKey(JUMP_START, jump_index),
            node_interface.ActionKey(JUMP_END, default_index),
        ],
    )
    old_ranges = [index for index, _value in (interface.getTimeRangeItems() or [])]
    if old_ranges:
        interface.removeTimeRanges(old_ranges)
    interface.setTimeRange(START, END, 0)

    generation_result = cmds.motionMaker(
        generator,
        generate=True,
        actionStyleIndex=0,
        startFrame=START,
        endFrame=END,
    )

    pelvis = _namespaced(namespace, "c_pelvis")
    samples = []
    for frame in range(START, END + 1):
        vis_y = _world_y(visualization, frame)
        pelvis_y = _world_y(pelvis, frame)
        samples.append((frame, vis_y, pelvis_y, pelvis_y - vis_y))

    peak = max(samples, key=lambda row: row[3])
    trough = min(samples, key=lambda row: row[3])
    report = {
        "nodes": {
            "character": _long(character),
            "generator": _long(generator),
            "path": _long(path),
            "action": _long(action),
            "visualization": _long(visualization),
            "pelvis": pelvis,
        },
        "fps": 24,
        "range": [START, END],
        "jumpTagRange": [JUMP_START, JUMP_END],
        "freeModeLabel": free_mode,
        "actionGroups": groups,
        "movementTags": tags,
        "storedActionKeys": [
            {"time": key.time, "tag": key.tag} for key in interface.getKeyList(group_index)
        ],
        "activeWindows": interface.getTimeRangeItems(),
        "generationResult": generation_result,
        "visualizationYRange": [
            min(row[1] for row in samples),
            max(row[1] for row in samples),
        ],
        "pelvisResidualPeak": {"frame": peak[0], "value": peak[3]},
        "pelvisResidualTrough": {"frame": trough[0], "value": trough[3]},
        "sampleRows": [
            {
                "frame": row[0],
                "visualizationY": row[1],
                "pelvisY": row[2],
                "pelvisResidualY": row[3],
            }
            for row in samples[::10]
        ],
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    cmds.file(new=True, force=True)


if __name__ == "__main__":
    run()
