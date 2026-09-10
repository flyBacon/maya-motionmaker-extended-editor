"""Disposable Maya FBX axis/selection probe for 0.12.2.

Run with Maya 2027 mayapy. Files are written only to a temporary directory and
removed with it. This is an investigation script, not an exporter feature.
"""

from __future__ import annotations

import json
import os
import tempfile

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds
import maya.mel as mel


def build_fixture():
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    cmds.namespace(add="MMEExport_probe")
    root = cmds.createNode("joint", name="MMEExport_probe:root")
    child = cmds.createNode("joint", name="MMEExport_probe:child", parent=root)
    cmds.setAttr(child + ".translateY", 10.0)
    for frame, tx, tz, yaw, child_rx in (
        (1, 0.0, 0.0, 0.0, 0.0),
        (10, 12.0, 24.0, 35.0, 42.0),
    ):
        cmds.setKeyframe(root, attribute="translateX", time=frame, value=tx)
        cmds.setKeyframe(root, attribute="translateZ", time=frame, value=tz)
        cmds.setKeyframe(root, attribute="rotateY", time=frame, value=yaw)
        cmds.setKeyframe(child, attribute="rotateX", time=frame, value=child_rx)
    return root, child


def export_fbx(path, nodes, up_axis, include_children):
    cmds.select(nodes, replace=True)
    mel.eval("FBXResetExport")
    mel.eval("FBXExportAnimationOnly -v false")
    mel.eval("FBXExportBakeComplexAnimation -v true")
    mel.eval("FBXExportBakeComplexStart -v 1")
    mel.eval("FBXExportBakeComplexEnd -v 10")
    mel.eval("FBXExportBakeComplexStep -v 1")
    mel.eval("FBXExportInputConnections -v true")
    mel.eval(f"FBXExportIncludeChildren -v {'true' if include_children else 'false'}")
    mel.eval(f'FBXExportUpAxis "{up_axis}"')
    mel.eval("FBXExportInAscii -v true")
    escaped = path.replace('\\', '/').replace('"', '\\"')
    mel.eval(f'FBXExport -f "{escaped}" -s')


def import_summary(path):
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    escaped = path.replace('\\', '/').replace('"', '\\"')
    mel.eval("FBXResetImport")
    mel.eval(f'FBXImport -f "{escaped}"')
    joints = cmds.ls(type="joint", long=True) or []
    roots = [node for node in joints if not (cmds.listRelatives(node, parent=True) or [])]
    root = roots[0] if roots else ""
    children = cmds.listRelatives(root, allDescendents=True, fullPath=True, type="joint") or []
    child = children[0] if children else ""
    return {
        "joint_count": len(joints),
        "root": root,
        "root_rotate": cmds.xform(root, query=True, objectSpace=True, rotation=True) if root else [],
        "root_keys": cmds.keyframe(root, query=True, timeChange=True) or [],
        "child": child,
        "child_keys": cmds.keyframe(child, query=True, timeChange=True) or [] if child else [],
        "root_t10": (
            cmds.getAttr(root + ".translateX", time=10),
            cmds.getAttr(root + ".translateY", time=10),
            cmds.getAttr(root + ".translateZ", time=10),
        ) if root else (),
        "root_r10": (
            cmds.getAttr(root + ".rotateX", time=10),
            cmds.getAttr(root + ".rotateY", time=10),
            cmds.getAttr(root + ".rotateZ", time=10),
        ) if root else (),
        "child_rx10": cmds.getAttr(child + ".rotateX", time=10) if child else None,
    }


cmds.loadPlugin("fbxmaya", quiet=True)
results = {}
with tempfile.TemporaryDirectory(prefix="mme_fbx_axis_") as directory:
    for label, axis, explicit, include_children in (
        ("y_explicit", "y", True, False),
        ("z_explicit", "z", True, False),
        ("y_root_only_no_children", "y", False, False),
        ("y_root_only_with_children", "y", False, True),
    ):
        root, child = build_fixture()
        path = os.path.join(directory, label + ".fbx")
        export_fbx(path, [root, child] if explicit else [root], axis, include_children)
        results[label] = import_summary(path)

print(json.dumps(results, indent=2, sort_keys=True))

# Explicit root + child is stable across both axis metadata choices when FBX is
# round-tripped back into Maya's Y-up scene. No source/root counter-rotation is
# warranted by Maya data alone.
for label in ("y_explicit", "z_explicit"):
    assert results[label]["joint_count"] == 2
    assert results[label]["child_keys"]
    assert abs(results[label]["child_rx10"] - 42.0) < 1.0e-3
    assert max(abs(value) for value in results[label]["root_rotate"]) < 1.0e-3

# With IncludeChildren disabled, root-only selection cannot carry child
# animation. Explicit members are independent of that preset switch.
assert results["y_root_only_no_children"]["joint_count"] == 1
assert results["y_root_only_with_children"]["joint_count"] == 2

print("MOTIONMAKER_EXTENDED_FBX_AXIS_PROBE_OK")
