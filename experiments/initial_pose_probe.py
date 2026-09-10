"""Compare a fresh MotionMaker Character pose with stored joint bindPose matrices."""

import json
import math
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
    addCharacter="adsk_canine", namespace="initial_pose_probe", characterVersion=1
)[0]
joints = cmds.motionMaker(character, info="joint_nodes") or []
maximum = 0.0
worst = ""
for joint in joints:
    bind = cmds.getAttr(joint + ".bindPose")
    if bind and len(bind) == 1 and isinstance(bind[0], (list, tuple)):
        bind = bind[0]
    world = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    error = max(abs(float(left) - float(right)) for left, right in zip(bind, world))
    if error > maximum:
        maximum = error
        worst = joint

print(json.dumps({"joint_count": len(joints), "max_matrix_error": maximum, "worst_joint": worst}, indent=2))
print("MOTIONMAKER_EXTENDED_INITIAL_POSE_PROBE_DONE")
