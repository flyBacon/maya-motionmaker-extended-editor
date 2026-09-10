"""Disposable real MotionMaker generation through ClipManager service."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_clip_generate", characterVersion=1
)[0]

generator_a = cmds.motionMaker(character, addGenerator=True)[0]
path_a = cmds.motionMaker(generator_a, addPathLocator=True)[0]
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]
generator_b = cmds.motionMaker(character, addGenerator=True)[0]
path_b = cmds.motionMaker(generator_b, addPathLocator=True)[0]
action_b = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]

manager = clip_manager.ClipManager()
# At 24 fps these reserve 1-60 and 61-120 respectively.
clip_a = manager.add("Clip A", generator_a, action_a, 25, 36)
clip_b = manager.add("Clip B", generator_b, action_b, 85, 96)

# Explicit selection generation uses the selected Clip's UUID routing but the
# exact highlighted sf/ef. This explicit operation is intentionally not
# clamped to the Clip output/context boundaries.
selection_calls = []


def selection_command(generator, **kwargs):
    selection_calls.append((generator, kwargs))
    return "selection-generated"


cmds.playbackOptions(minTime=500, maxTime=700)
cmds.currentTime(543)
cmds.select(path_a, replace=True)
selection_before = cmds.ls(selection=True, long=True) or []
assert manager.generate_selection(clip_b, 88, 91, command=selection_command) == "selection-generated"
assert len(selection_calls) == 1
selection_generator, selection_kwargs = selection_calls[0]
assert clip_manager.node_uuid(selection_generator) == clip_b.generator_uuid
assert selection_kwargs["generate"] is True
assert selection_kwargs["sf"] == 88.0
assert selection_kwargs["ef"] == 91.0
assert selection_kwargs["asi"] == manager.resolve(clip_b).action_style_index
assert cmds.playbackOptions(query=True, minTime=True) == 500.0
assert cmds.playbackOptions(query=True, maxTime=True) == 700.0
assert cmds.currentTime(query=True) == 543.0
assert (cmds.ls(selection=True, long=True) or []) == selection_before

for explicit_range in ((1, 24), (84, 91), (88, 97), (97, 120)):
    manager.generate_selection(
        clip_b, explicit_range[0], explicit_range[1], command=selection_command
    )
    assert selection_calls[-1][1]["sf"] == float(explicit_range[0])
    assert selection_calls[-1][1]["ef"] == float(explicit_range[1])

for invalid_range in ((92, 91),):
    try:
        manager.generate_selection(
            clip_b, invalid_range[0], invalid_range[1], command=selection_command
        )
    except clip_manager.ClipManagerError:
        pass
    else:
        raise AssertionError(f"Expected selection range rejection: {invalid_range}")
assert len(selection_calls) == 5

# Deliberately make B's Action Active Window too short. Generate must repair it
# before calling the native MotionMaker command.
action_b_interface = clip_manager.action_interface.NodeInterface(action_b)
range_indices = [item[0] for item in action_b_interface.getTimeRangeItems() or []]
if range_indices:
    action_b_interface.removeTimeRanges(range_indices)
action_b_interface.setTimeRange(90, 92, 4)
assert not clip_manager.action_style_covers_range(action_b, 85, 96)

# Generate B through the record alone; no hierarchy/Maya selection dependency.
# Custom framing is a sentinel: generate must leave it and current time intact.
cmds.playbackOptions(minTime=500, maxTime=700)
cmds.currentTime(555)
cmds.select(clear=True)
cmds.setAttr(generator_a + ".generatorEnabled", False)
cmds.setAttr(generator_b + ".generatorEnabled", True)
assert manager.generate(clip_b) is not False
assert clip_manager.action_style_covers_range(action_b, 85, 96)
assert cmds.playbackOptions(query=True, minTime=True) == 500.0
assert cmds.playbackOptions(query=True, maxTime=True) == 700.0
assert cmds.currentTime(query=True) == 555.0

# Add sentinels well outside A. Regenerating A must not remove/change them.
joints = cmds.ls("extended_clip_generate:*", type="joint", long=True) or []
sentinel_plug = ""
for joint in joints:
    plug = joint + ".translateX"
    if cmds.objExists(plug) and not cmds.getAttr(plug, lock=True):
        try:
            cmds.setKeyframe(plug, time=160, value=123.456)
            cmds.setKeyframe(plug, time=170, value=234.567)
            sentinel_plug = plug
            break
        except RuntimeError:
            continue
assert sentinel_plug, "Could not find a writable Character joint channel"

before_times = cmds.keyframe(
    sentinel_plug, query=True, time=(160, 170), timeChange=True
) or []
before_values = cmds.keyframe(
    sentinel_plug, query=True, time=(160, 170), valueChange=True
) or []

cmds.playbackOptions(minTime=500, maxTime=700)
cmds.currentTime(566)
cmds.select(clear=True)
cmds.setAttr(generator_a + ".generatorEnabled", True)
cmds.setAttr(generator_b + ".generatorEnabled", False)
assert manager.generate(clip_a) is not False
assert cmds.playbackOptions(query=True, minTime=True) == 500.0
assert cmds.playbackOptions(query=True, maxTime=True) == 700.0
assert cmds.currentTime(query=True) == 566.0

after_times = cmds.keyframe(
    sentinel_plug, query=True, time=(160, 170), timeChange=True
) or []
after_values = cmds.keyframe(
    sentinel_plug, query=True, time=(160, 170), valueChange=True
) or []
assert after_times == before_times == [160.0, 170.0]
assert after_values == before_values

assert clip_manager.node_uuid(manager.resolve(clip_a).generator) == clip_a.generator_uuid
assert clip_manager.node_uuid(manager.resolve(clip_b).generator) == clip_b.generator_uuid
print("EXPECTED_CLIP_PATHS", path_a, path_b)
print("PRESERVED_SENTINEL", sentinel_plug, after_values)
print("MOTIONMAKER_EXTENDED_CLIP_GENERATION_OK")
