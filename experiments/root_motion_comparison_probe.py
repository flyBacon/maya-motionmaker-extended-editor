"""Compact numerical comparisons for the root-motion investigation.

This is intentionally independent from ``motionmaker_extended`` production code.
It creates only an unsaved in-memory Maya scene.
"""

from __future__ import annotations

import json
import math

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


def long_name(node):
    return (cmds.ls(node, long=True) or [node])[0]


def shape(node, node_type):
    return next(
        (
            item
            for item in (cmds.listRelatives(node, shapes=True, fullPath=True) or [])
            if cmds.nodeType(item) == node_type
        ),
        "",
    )


def namespaced(namespace, short_name):
    return (cmds.ls(f"{namespace}:{short_name}", long=True) or [""])[0]


def position(node, frame):
    cmds.currentTime(frame)
    return [float(value) for value in cmds.xform(node, q=True, ws=True, t=True)]


def planar_distance(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


def heading(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[2] - a[2]))


def local_point_to_world_matrix(local_point, matrix):
    return [
        local_point[0] * matrix[0] + local_point[1] * matrix[4] + local_point[2] * matrix[8] + matrix[12],
        local_point[0] * matrix[1] + local_point[1] * matrix[5] + local_point[2] * matrix[9] + matrix[13],
        local_point[0] * matrix[2] + local_point[1] * matrix[6] + local_point[2] * matrix[10] + matrix[14],
    ]


def make_setup(namespace, alignment=1.0, orientation=0.0, snap_distance=100.0, visualization=False):
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    path_shape = shape(path, "momaPathLocator")
    cmds.setAttr(path_shape + ".alignment", alignment)
    cmds.setAttr(path_shape + ".orientation", orientation)
    cmds.setAttr(path_shape + ".pathSnapMaxDistance", snap_distance)
    # Non-default sentinels prove these "Correction" attrs are preserved inputs,
    # rather than destinations to which generation writes actual corrections.
    cmds.setAttr(path_shape + ".pathSnapMaxDistanceCorrection", 7.5)
    cmds.setAttr(path_shape + ".pathSnapMaxTimeOffsetCorrection", 0.25)
    for frame, xyz in ((1, (0.0, 0.0, 0.0)), (120, (200.0, 24.0, 200.0))):
        for axis, value in zip("XYZ", xyz):
            cmds.setKeyframe(path, at="translate" + axis, t=frame, v=value)
    from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface

    action_ifc = node_interface.NodeInterface(action)
    old_ranges = [item[0] for item in (action_ifc.getTimeRangeItems() or [])]
    if old_ranges:
        action_ifc.removeTimeRanges(old_ranges)
    action_ifc.setTimeRange(25, 96, 4)
    vis_transform = ""
    vis_shape = ""
    if visualization:
        vis_transform = cmds.motionMaker(generator, avs=True)[0]
        vis_shape = shape(vis_transform, "momaVisualization")
    cmds.motionMaker(generator, generate=True, asi=0, sf=25, ef=96)
    return {
        "character": long_name(character),
        "generator": long_name(generator),
        "path": long_name(path),
        "pathShape": path_shape,
        "visualizationShape": vis_shape,
        "visualizationTransform": long_name(vis_transform) if vis_transform else "",
        "pelvis": namespaced(namespace, "c_pelvis"),
        "spine6": namespaced(namespace, "c_spine_06"),
    }


def orientation_case(namespace, alignment, orientation):
    setup = make_setup(namespace, alignment, orientation)
    samples = []
    for frame in (60, 85, 96):
        pelvis = position(setup["pelvis"], frame)
        spine = position(setup["spine6"], frame)
        samples.append(
            {
                "frame": frame,
                "derivedBodyHeadingDegrees": heading(pelvis, spine),
                "pelvis": pelvis,
                "spine6": spine,
            }
        )
    return {
        "alignment": alignment,
        "orientation": orientation,
        "authoredPathTangentHeadingDegrees": 45.0,
        "samples": samples,
        "correctionValuesAfterGeneration": {
            "distance": cmds.getAttr(setup["pathShape"] + ".pathSnapMaxDistanceCorrection"),
            "time": cmds.getAttr(setup["pathShape"] + ".pathSnapMaxTimeOffsetCorrection"),
            "distanceKeyTimes": cmds.keyframe(
                setup["pathShape"] + ".pathSnapMaxDistanceCorrection", q=True, tc=True
            )
            or [],
            "timeKeyTimes": cmds.keyframe(
                setup["pathShape"] + ".pathSnapMaxTimeOffsetCorrection", q=True, tc=True
            )
            or [],
        },
    }


def snap_case(namespace, snap_distance):
    setup = make_setup(namespace, 1.0, 0.0, snap_distance, visualization=True)
    rows = []
    for frame in (25, 36, 60, 85, 96):
        pelvis = position(setup["pelvis"], frame)
        path = position(setup["path"], frame)
        cmds.currentTime(frame)
        target = list(cmds.getAttr(setup["visualizationShape"] + ".targetPathPoint")[0])
        closest = list(cmds.getAttr(setup["visualizationShape"] + ".closestPathPoint")[0])
        future = list(cmds.getAttr(setup["visualizationShape"] + ".futurePathPoint")[0])
        reported_distance = float(cmds.getAttr(setup["visualizationShape"] + ".pathDistance"))
        time_offset = float(cmds.getAttr(setup["visualizationShape"] + ".timeOffset"))
        rows.append(
            {
                "frame": frame,
                "path": path,
                "pelvis": pelvis,
                "targetPathPoint": target,
                "closestPathPoint": closest,
                "futurePathPoint": future,
                "pathToPelvisPlanarDistance": planar_distance(path, pelvis),
                "targetToPelvisPlanarDistance": planar_distance(target, pelvis),
                "visualizationPathDistance": reported_distance,
                "timeOffsetSeconds": time_offset,
            }
        )
    cmds.currentTime(60)
    raw_path_data = list(cmds.getAttr(setup["visualizationShape"] + ".pathData"))
    if len(raw_path_data) == 1 and isinstance(raw_path_data[0], (list, tuple)):
        raw_path_data = list(raw_path_data[0])
    points = [raw_path_data[index : index + 10] for index in range(0, len(raw_path_data), 10)]
    visualization_matrix = cmds.xform(
        setup["visualizationTransform"], q=True, ws=True, matrix=True
    )
    comparison = {}
    for label, point_index, comparison_frame in (("past", 0, 36), ("current", 6, 60), ("future", 12, 84)):
        reconstructed = local_point_to_world_matrix(points[point_index], visualization_matrix)
        actual_pelvis = position(setup["pelvis"], comparison_frame)
        authored_path = position(setup["path"], comparison_frame)
        comparison[label] = {
            "pointIndex": point_index,
            "comparisonFrame": comparison_frame,
            "reconstructedWorldPlanar": reconstructed,
            "actualPelvis": actual_pelvis,
            "authoredPath": authored_path,
            "distanceToActualPelvis": planar_distance(reconstructed, actual_pelvis),
            "distanceToAuthoredPath": planar_distance(reconstructed, authored_path),
        }
    return {
        "snapMaxDistance": snap_distance,
        "samples": rows,
        "pathData": {
            "scalarCount": len(raw_path_data),
            "inferredPointCount": len(points),
            "stride": 10,
            "currentPointIndex": min(range(len(points)), key=lambda index: abs(points[index][0]) + abs(points[index][2])),
            "allPositionY": [point[1] for point in points],
            "allDirectionY": [point[4] for point in points],
            "allVelocityY": [point[7] for point in points],
            "points": points,
            "worldComparisonAtFrame60UsingVisualizationMatrix": comparison,
        },
    }


def run():
    cmds.loadPlugin("motionMaker", quiet=True)
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    report = {
        "orientationCases": [
            orientation_case("orient_a1_o0", 1.0, 0.0),
            orientation_case("orient_a1_o30", 1.0, 30.0),
            orientation_case("orient_a0_o0", 0.0, 0.0),
            orientation_case("orient_a0_o30", 0.0, 30.0),
        ],
        "snapCases": [
            snap_case("snap_default", 100.0),
            snap_case("snap_zero", 0.0),
        ],
    }
    print("ROOT_MOTION_COMPARISON_JSON_BEGIN")
    print(json.dumps(report, indent=2, sort_keys=True))
    print("ROOT_MOTION_COMPARISON_JSON_END")


if __name__ == "__main__":
    try:
        run()
    finally:
        maya.standalone.uninitialize()
