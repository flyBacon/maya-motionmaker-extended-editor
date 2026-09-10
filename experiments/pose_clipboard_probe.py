"""Minimal Maya 2027 native clipboard anchor/placement parity probe.

Shipped UI mapping checked in ``node_interface.py``:
Back -> ``paste:back:*``; All on Path -> ``:single``;
Relative to Anchor Point -> ``:group``.
"""

import json
import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motionmaker_extended")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="pose_clip_probe", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
path = cmds.motionMaker(generator, addPathLocator=True)[0]
cmds.motionMaker(generator, addActionStyle="basic_wolf")
for frame, value in ((-20, -100.0), (60, 300.0)):
    cmds.setKeyframe(path, attribute="translateZ", time=frame, value=value)

plugs = cmds.motionMaker(character, info="joint_plugs") or []
joint_plug = next(plug for plug in plugs if plug.endswith(".translateX"))
for frame in range(1, 7):
    cmds.setKeyframe(joint_plug, time=frame, value=float(frame * 10))

cmds.motionMaker(generator, sf=1, ef=6, clip="copy")
valid_count = cmds.motionMaker(character, info="valid_clip")


def run_case(name, mode, sf=None, ef=None):
    cmds.cutKey(plugs, clear=True)
    cmds.currentTime(20)
    kwargs = {"clip": mode}
    if sf is not None:
        kwargs["sf"] = sf
    if ef is not None:
        kwargs["ef"] = ef
    exception = ""
    try:
        cmds.motionMaker(generator, **kwargs)
    except Exception as exc:
        exception = f"{type(exc).__name__}: {exc}"
    key_times = cmds.keyframe(joint_plug, query=True, timeChange=True) or []
    key_values = cmds.keyframe(joint_plug, query=True, valueChange=True) or []
    return {
        "case": name,
        "mode": mode,
        "sf": sf,
        "ef": ef,
        "exception": exception,
        "key_times": key_times,
        "key_values": key_values,
    }


results = {
    "stock_ui_mapping": {
        "Anchor Point: Back": "paste:back:*",
        "Placement: All on Path": "*:single",
        "Placement: Relative to Anchor Point": "*:group",
    },
    "valid_clip": valid_count,
    "cases": [
        run_case("back_group", "paste:back:group"),
        run_case("front_group", "paste:front:group"),
        run_case("back_single", "paste:back:single"),
        run_case("front_single", "paste:front:single"),
        run_case("back_group_sfef_20_22", "paste:back:group", 20, 22),
        run_case("front_group_sfef_18_20", "paste:front:group", 18, 20),
    ],
}
print(json.dumps(results, indent=2, sort_keys=True))
print("MOTIONMAKER_EXTENDED_POSE_CLIPBOARD_PROBE_DONE")
