"""Disposable stock MotionMaker Path.orientation Generate reproduction matrix."""

import json
import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

PROJECT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motionmaker_extended")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, generator_management

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="orientation_probe", characterVersion=1
)[0]


def curve_report(node, attribute):
    curves = cmds.listConnections(
        f"{node}.{attribute}", source=True, destination=False, type="animCurve"
    ) or []
    return [
        {
            "node": curve,
            "uuid": (cmds.ls(curve, uuid=True) or [""])[0],
            "times": cmds.keyframe(curve, query=True, timeChange=True) or [],
            "values": cmds.keyframe(curve, query=True, valueChange=True) or [],
            "in_tangent": cmds.keyTangent(curve, query=True, inTangentType=True) or [],
            "out_tangent": cmds.keyTangent(curve, query=True, outTangentType=True) or [],
        }
        for curve in curves
    ]


def build_case(label, setup):
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization, _ = generator_management.ensure_generator_visualization(generator)
    for frame, value in ((1, 0.0), (24, 90.0)):
        cmds.setKeyframe(path, attribute="translateZ", time=frame, value=value)
    setup(path)
    return label, generator, path, action, visualization


cases = [
    build_case("A_unkeyed_zero", lambda path: None),
    build_case("B_unkeyed_nonzero", lambda path: cmds.setAttr(path + ".orientation", 25.0)),
    build_case("C_one_key", lambda path: cmds.setKeyframe(path, attribute="orientation", time=1, value=25.0)),
    build_case(
        "D_two_constant_keys",
        lambda path: [
            cmds.setKeyframe(path, attribute="orientation", time=time, value=25.0)
            for time in (1, 24)
        ],
    ),
    build_case(
        "E_animated_keys",
        lambda path: [
            cmds.setKeyframe(path, attribute="orientation", time=time, value=value)
            for time, value in ((1, 0.0), (12, 80.0), (24, -35.0))
        ],
    ),
]

results = []
for label, generator, path, action, visualization in cases:
    for other in cmds.ls(type="momaGenerator", long=True) or []:
        cmds.setAttr(other + ".generatorEnabled", other == cmds.ls(generator, long=True)[0])
    repetitions = 5 if label == "E_animated_keys" else 2
    for attempt in range(repetitions):
        current_before = 3.0 + attempt
        cmds.currentTime(current_before)
        exception = ""
        result = None
        try:
            result = cmds.motionMaker(
                generator, generate=True, asi=0, sf=1.0, ef=12.0
            )
        except Exception as exc:
            exception = f"{type(exc).__name__}: {exc}"
        generated = cmds.motionMaker(generator, info="generation_range") or []
        joint_nodes = cmds.motionMaker(character, info="joint_nodes") or []
        joint_curves = {
            (cmds.ls(joint, uuid=True) or [joint])[0]: len(
                cmds.listConnections(
                    joint, source=True, destination=False, type="animCurve"
                ) or []
            )
            for joint in joint_nodes
        }
        results.append(
            {
                "case": label,
                "attempt": attempt + 1,
                "generator_uuid": (cmds.ls(generator, uuid=True) or [""])[0],
                "path_uuid": (cmds.ls(path, uuid=True) or [""])[0],
                "orientation": curve_report(path, "orientation"),
                "sf": 1.0,
                "ef": 12.0,
                "current_time_before": current_before,
                "current_time_after": cmds.currentTime(query=True),
                "native_return": result,
                "exception": exception,
                "generation_range": generated,
                "visualization_curves": {
                    attr: curve_report(visualization, attr)
                    for attr in ("translateX", "translateY", "translateZ", "rotateY")
                },
                "source_joint_curve_counts": joint_curves,
                "source_joint_zero_curve_count": sum(
                    count == 0 for count in joint_curves.values()
                ),
            }
        )

report_path = "/tmp/motionmaker_extended_generate_orientation_probe.json"
with open(report_path, "w", encoding="utf-8") as stream:
    json.dump(results, stream, indent=2, sort_keys=True, default=str)

for item in results:
    visualization_key_counts = {
        attribute: sum(len(curve["times"]) for curve in curves)
        for attribute, curves in item["visualization_curves"].items()
    }
    joint_counts = list(item["source_joint_curve_counts"].values())
    print(
        "ORIENTATION_PROBE_SUMMARY",
        json.dumps(
            {
                "case": item["case"],
                "attempt": item["attempt"],
                "orientation_key_count": sum(
                    len(curve["times"]) for curve in item["orientation"]
                ),
                "exception": item["exception"],
                "native_return": item["native_return"],
                "generation_range": item["generation_range"],
                "visualization_key_counts": visualization_key_counts,
                "joint_curve_count_min": min(joint_counts) if joint_counts else 0,
                "joint_curve_count_max": max(joint_counts) if joint_counts else 0,
                "source_joint_zero_curve_count": item[
                    "source_joint_zero_curve_count"
                ],
            },
            sort_keys=True,
            default=str,
        ),
    )
print("ORIENTATION_PROBE_REPORT", report_path)
print("MOTIONMAKER_EXTENDED_GENERATE_ORIENTATION_PROBE_DONE")
