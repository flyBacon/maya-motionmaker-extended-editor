"""Native clipboard parity, FPS+1 planning and hard boundary tests."""

import os
import sys
import time

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, pose_keys


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
cmds.playbackOptions(minTime=1, maxTime=400)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="pose_keys_test", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
path = cmds.motionMaker(generator, addPathLocator=True)[0]
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]

manager = clip_manager.ClipManager()
source = manager.add("Source", generator, action, 25, 124)  # reserved 1..148
target = manager.add("Target", generator, action, 173, 272)  # reserved 149..296

# Raw timeControl rangeArray has an exclusive upper bound. Stock MotionMaker
# consumes playbackOptions' inclusive selection endpoints; Extended follows it.
cmds.playbackOptions(selectionVisible=False)
cmds.currentTime(17)
selection_plan = pose_keys.copy_selection_plan()
assert (selection_plan.start, selection_plan.end, selection_plan.frame_count) == (
    17.0,
    17.0,
    1,
)
cmds.playbackOptions(
    selectionStartTime=10,
    selectionEndTime=20,
    selectionVisible=True,
)
selection_plan = pose_keys.copy_selection_plan()
assert (selection_plan.start, selection_plan.end, selection_plan.frame_count) == (
    10.0,
    20.0,
    11,
)

# Smart Copy is capped at C historical frames + Current = C+1 poses and keeps
# the newest history nearest Current.
cmds.playbackOptions(selectionVisible=False)
assert not pose_keys.smart_copy_plan(manager, source, 0).enabled
assert pose_keys.smart_copy_plan(manager, source, 17).frame_count == 17
film_plan = pose_keys.smart_copy_plan(manager, source, 90)
assert (film_plan.start, film_plan.end, film_plan.frame_count) == (66.0, 90.0, 25)

for unit, context, expected_start, expected_count in (
    ("film", 24, 66.0, 25),
    ("ntsc", 30, 60.0, 31),
    ("ntscf", 60, 30.0, 61),
):
    cmds.currentUnit(time=unit)
    assert clip_manager.context_frames() == context
    plan = pose_keys.smart_copy_plan(manager, source, 90)
    assert (plan.start, plan.end, plan.frame_count) == (
        expected_start,
        90.0,
        expected_count,
    )
cmds.currentUnit(time="film")

# Smart Copy treats the exact Clip Start as part of its left/context side.
# Adjacent integer frames retain the established branches.  At 30 fps this
# production-sized example is inclusive Pre..Start = 31 poses.
boundary = manager.add("Boundary", generator, action, 2416, 2550)
cmds.currentUnit(time="ntsc")
before_start = pose_keys.smart_copy_plan(manager, boundary, 2415)
at_start = pose_keys.smart_copy_plan(manager, boundary, 2416)
after_start = pose_keys.smart_copy_plan(manager, boundary, 2417)
assert (before_start.start, before_start.end, before_start.frame_count) == (
    2386.0, 2415.0, 30,
)
assert (at_start.start, at_start.end, at_start.frame_count) == (
    2386.0, 2416.0, 31,
)
assert at_start.label == "Copy Poses 2386–2416"
assert (after_start.start, after_start.end, after_start.frame_count) == (
    2416.0, 2417.0, 2,
)
for unit, context in (("film", 24), ("ntscf", 60)):
    cmds.currentUnit(time=unit)
    plan = pose_keys.smart_copy_plan(manager, boundary, boundary.start_frame)
    assert (plan.start, plan.end, plan.frame_count) == (
        boundary.start_frame - context,
        boundary.start_frame,
        context + 1,
    )
cmds.currentUnit(time="film")

# Capture Initial Pose before animation is authored.
initial_node = pose_keys.ensure_initial_pose_snapshot(character)
assert initial_node and cmds.objExists(initial_node)

plugs = pose_keys.character_joint_plugs(character)
joint_plug = next(plug for plug in plugs if plug.endswith(".translateX"))
for frame in range(1, 125):
    cmds.setKeyframe(joint_plug, time=frame, value=float(frame * 3))
cmds.setKeyframe(joint_plug, time=-5, value=-500)
cmds.setKeyframe(joint_plug, time=297, value=29700)
cmds.setKeyframe(path, attribute="translateX", time=10, value=4)
cmds.setKeyframe(path, attribute="orientation", time=20, value=35)

# Explicit Copy Selection is exact and unrestricted.
cmds.playbackOptions(selectionVisible=False)
cmds.currentTime(17)
single = pose_keys.copy_selection(manager, source)
assert (single.source_start, single.source_end, single.frame_count) == (17.0, 17.0, 1)
assert pose_keys.clipboard_status(character).label == "Clipboard: 1 pose"

cmds.playbackOptions(
    selectionStartTime=10,
    selectionEndTime=20,
    selectionVisible=True,
)
selected = pose_keys.copy_selection(manager, source)
assert (selected.source_start, selected.source_end, selected.frame_count) == (
    10.0,
    20.0,
    11,
)
cmds.playbackOptions(selectionVisible=False)

# A maximum 24fps Smart Copy is 25 poses. At another Clip Start it fills
# exactly Pre..Start, including both inclusive boundary frames.
cmds.currentUnit(time="ntsc")
cmds.currentTime(boundary.start_frame)
boundary_copy = pose_keys.copy_poses(manager, boundary)
assert (
    boundary_copy.source_start,
    boundary_copy.source_end,
    boundary_copy.frame_count,
) == (2386.0, 2416.0, 31)
cmds.currentUnit(time="film")
cmds.currentTime(90)
copied = pose_keys.copy_poses(manager, source)
assert (copied.source_start, copied.source_end, copied.frame_count) == (66.0, 90.0, 25)
cmds.currentTime(target.start_frame)
paste_plan = pose_keys.smart_paste_plan(manager, target)
assert paste_plan.enabled
assert (paste_plan.destination_start, paste_plan.destination_end) == (149.0, 173.0)
assert paste_plan.destination_start == manager.timing(target).reserved_start
assert paste_plan.destination_end == target.start_frame
assert paste_plan.label == "Paste 25 Poses"

assert pose_keys.native_paste_mode(pose_keys.PLACEMENT_ALL_ON_PATH) == "paste:back:single"
assert pose_keys.native_paste_mode(pose_keys.PLACEMENT_RELATIVE_TO_ANCHOR) == "paste:back:group"

# Direct Stock/backend-equivalent paste and Extended Smart Paste must produce
# identical keyed values. Extended adds only arithmetic preflight + undo chunk.
def sampled_values():
    result = {}
    for plug in plugs[:24]:
        times = cmds.keyframe(plug, query=True, time=(149, 173), timeChange=True) or []
        values = cmds.keyframe(plug, query=True, time=(149, 173), valueChange=True) or []
        if times:
            result[plug] = tuple(zip(times, values))
    return result


cmds.undoInfo(openChunk=True, chunkName="Native Paste Baseline")
native_started = time.perf_counter()
cmds.motionMaker(generator, clip="paste:back:single")
native_elapsed = time.perf_counter() - native_started
cmds.undoInfo(closeChunk=True)
native_result = sampled_values()
assert native_result
cmds.undo()

extended_started = time.perf_counter()
pose_keys.smart_paste(manager, target, pose_keys.PLACEMENT_ALL_ON_PATH)
extended_elapsed = time.perf_counter() - extended_started
extended_result = sampled_values()
assert extended_result == native_result

# An explicit 80-pose clipboard remains exact; if Back placement would cross
# Pre, the native command is never invoked and destination keys remain unchanged.
cmds.playbackOptions(selectionStartTime=1, selectionEndTime=80, selectionVisible=True)
explicit = pose_keys.copy_selection(manager, source)
assert explicit.frame_count == 80
cmds.playbackOptions(selectionVisible=False)
cmds.currentTime(target.start_frame)
blocked = pose_keys.smart_paste_plan(manager, target)
assert not blocked.enabled
before = sampled_values()
try:
    pose_keys.smart_paste(manager, target)
except pose_keys.PoseKeysError:
    pass
else:
    raise AssertionError("Oversized paste was not blocked")
assert sampled_values() == before

# Inclusive upper boundary is legal.
cmds.currentTime(17)
pose_keys.copy_selection(manager, source)
cmds.currentTime(manager.timing(target).reserved_end)
assert pose_keys.smart_paste_plan(manager, target).enabled

# Delete Clip Keys affects only generated Character plugs in Pre..Post. Path
# animation, adjacent/outside keys, metadata and scene UI state survive.
cmds.playbackOptions(minTime=500, maxTime=600)
cmds.currentTime(555)
cmds.select(path, replace=True)
state = (
    cmds.currentTime(query=True),
    cmds.playbackOptions(query=True, minTime=True),
    cmds.playbackOptions(query=True, maxTime=True),
    tuple(cmds.ls(selection=True, uuid=True) or []),
)
result = pose_keys.delete_clip_keys(manager, source)
assert result.removed_key_count > 0
assert cmds.keyframe(joint_plug, query=True, time=(-5, -5), valueChange=True) == [-500.0]
assert cmds.keyframe(joint_plug, query=True, time=(297, 297), valueChange=True) == [29700.0]
assert cmds.keyframe(path + ".translateX", query=True, timeChange=True) == [10.0]
assert cmds.keyframe(path + ".orientation", query=True, timeChange=True) == [20.0]
assert manager.get(source.record_id).name == "Source"
assert (
    cmds.currentTime(query=True),
    cmds.playbackOptions(query=True, minTime=True),
    cmds.playbackOptions(query=True, maxTime=True),
    tuple(cmds.ls(selection=True, uuid=True) or []),
) == state
cmds.undo()
assert cmds.keyframe(joint_plug, query=True, time=(25, 25), keyframeCount=True) == 1

print(
    "MOTIONMAKER_EXTENDED_POSE_KEYS_SERVICE_TEST_PASSED",
    "native_seconds=", native_elapsed,
    "extended_seconds=", extended_elapsed,
)
