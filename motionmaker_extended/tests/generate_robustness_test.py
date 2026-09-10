"""Detectable native Generate failures roll back and never advance Prep state."""

import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="generate_robustness", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = cmds.motionMaker(generator, avs=True)[0]
manager = clip_manager.ClipManager()
record = manager.add("Detect Partial Failure", generator, action, 10, 11)
for frame in (10, 11):
    for channel, value in (
        ("translateX", float(frame)),
        ("translateY", 0.0),
        ("translateZ", float(frame) * 2.0),
        ("rotateY", float(frame) * 3.0),
    ):
        cmds.setKeyframe(visualization, attribute=channel, time=frame, value=value)
root_motion.prepare_clip(manager, record)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY

joint = (cmds.motionMaker(character, info="joint_nodes") or [])[0]
plug = joint + ".translateX"
cmds.setKeyframe(plug, time=10, value=5.0)
cmds.currentTime(777)
cmds.playbackOptions(minTime=700, maxTime=900)
cmds.select(generator, replace=True)
original_motion_maker = cmds.motionMaker


def partial_return(*args, **kwargs):
    if kwargs.get("generate"):
        cmds.setKeyframe(plug, time=10, value=99.0)
        # Simulates a native call that returns after writing only part of the
        # requested curves.  Coverage audit must reject and undo it.
        return [0]
    return original_motion_maker(*args, **kwargs)


cmds.motionMaker = partial_return
try:
    try:
        manager.generate(record)
    except clip_manager.ClipManagerError as exc:
        assert "coverage" in str(exc)
    else:
        raise AssertionError("Incomplete native output was accepted")
finally:
    cmds.motionMaker = original_motion_maker

assert cmds.getAttr(plug, time=10) == 5.0
assert manager.last_generation_audit is not None
assert not manager.last_generation_audit.passed
assert cmds.currentTime(query=True) == 777.0
assert cmds.playbackOptions(query=True, minTime=True) == 700.0
assert cmds.playbackOptions(query=True, maxTime=True) == 900.0
assert cmds.ls(selection=True, long=True) == cmds.ls(generator, long=True)
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY


def partial_exception(*args, **kwargs):
    if kwargs.get("generate"):
        cmds.setKeyframe(plug, time=10, value=123.0)
        raise RuntimeError("Failed to add keys to anim curve")
    return original_motion_maker(*args, **kwargs)


cmds.motionMaker = partial_exception
try:
    try:
        manager.generate(record)
    except RuntimeError as exc:
        assert "Failed to add keys" in str(exc)
    else:
        raise AssertionError("Native write exception was swallowed")
finally:
    cmds.motionMaker = original_motion_maker

assert cmds.getAttr(plug, time=10) == 5.0
assert cmds.currentTime(query=True) == 777.0
assert cmds.playbackOptions(query=True, minTime=True) == 700.0
assert cmds.playbackOptions(query=True, maxTime=True) == 900.0
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
print("MOTIONMAKER_EXTENDED_GENERATE_ROBUSTNESS_OK")
