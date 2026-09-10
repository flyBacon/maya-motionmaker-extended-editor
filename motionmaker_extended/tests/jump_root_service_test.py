"""Real MotionMaker Jump -> canonical export integration and rollback regression."""

import os
import sys

import maya.standalone


maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as action_interface
from motionmaker_extended import clip_manager, jump_root, root_motion


cmds.loadPlugin("motionMaker", quiet=True)


def build_case(namespace, jump_start, jump_end, path_y_end=0.0, end=180, distance=450.0):
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    cmds.playbackOptions(minTime=1, maxTime=end, animationStartTime=1, animationEndTime=end)
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    path = cmds.motionMaker(generator, addPathLocator=True)[0]
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization = cmds.motionMaker(generator, avs=True)[0]
    for frame, xyz in (
        (1, (0.0, 0.0, 0.0)),
        (end, (0.0, float(path_y_end), float(distance))),
    ):
        for axis, value in zip("XYZ", xyz):
            cmds.setKeyframe(path, attribute="translate" + axis, time=frame, value=value)
    interface = action_interface.NodeInterface(action)
    group = interface.getActionGroupIndex("movement")
    tags = interface.getActionTagNames(group)
    keys = [action_interface.ActionKey(1, tags.index("default"))]
    if jump_start is not None:
        keys.extend(
            (
                action_interface.ActionKey(jump_start, tags.index("jump")),
                action_interface.ActionKey(jump_end, tags.index("default")),
            )
        )
    interface.setKeyList(group, keys)
    old_ranges = [index for index, _value in (interface.getTimeRangeItems() or [])]
    if old_ranges:
        interface.removeTimeRanges(old_ranges)
    interface.setTimeRange(1, end, 0)
    result = cmds.motionMaker(
        generator,
        generate=True,
        actionStyleIndex=0,
        startFrame=1,
        endFrame=end,
    )
    assert result is not False
    return character, generator, path, action, visualization


# One generated Character supplies separated Ground/Jump/Ground Clip ranges.
character, generator, path, action, visualization = build_case(
    "jump_root_service", 70, 110
)
manager = clip_manager.ClipManager()
ground_a = manager.add("Ground A", generator, action, 1, 20)
jump_b = manager.add("Jump B", generator, action, 70, 130)

result_a = root_motion.prepare_clip(manager, ground_a)
assert result_a.root_policy == "ground"
assert result_a.validation.passed
ground_a_root = {}
for frame in (1, 10, 20):
    cmds.currentTime(frame)
    ground_a_root[frame] = tuple(
        cmds.xform(result_a.export_root, query=True, worldSpace=True, matrix=True)
    )

result_b = root_motion.prepare_clip(manager, jump_b)
assert result_b.root_policy == jump_root.POLICY_NAME
assert result_b.jump_bout is not None
assert result_b.jump_peak > 2.0
assert result_b.validation.passed
assert result_b.validation.max_pose_translation_error <= root_motion.TRANSLATION_TOLERANCE
assert result_b.validation.max_pose_orientation_error_degrees <= root_motion.ORIENTATION_TOLERANCE_DEGREES
assert root_motion.preparation_state(manager, jump_b).state == root_motion.PREP_READY

first_clear, first_support = result_b.jump_bout
for frame in (70, first_clear, result_b.jump_peak_frame, first_support, 114, 130):
    cmds.currentTime(frame)
    root_y = cmds.xform(result_b.export_root, query=True, worldSpace=True, translation=True)[1]
    ground_y = cmds.xform(visualization, query=True, worldSpace=True, translation=True)[1]
    if frame in (70, first_clear, first_support, 114, 130):
        assert abs(root_y - ground_y) < root_motion.ROOT_TRANSLATION_TOLERANCE
    if frame == result_b.jump_peak_frame:
        assert abs((root_y - ground_y) - result_b.jump_peak) < 0.15

# Multiple independent jump intent segments now create an explicit warned
# Ground-fallback Guide/Bake instead of blocking the authoring workflow.
canonical_uuid = cmds.ls(result_b.export_root, uuid=True)[0]
entries_before_invalid = cmds.getAttr(
    result_b.export_root + "." + root_motion.EXPORT_PREPARED_RANGES_ATTR
)
action_ifc = action_interface.NodeInterface(action)
movement_group = action_ifc.getActionGroupIndex("movement")
original_keys = action_ifc.getKeyList(movement_group)
tags = action_ifc.getActionTagNames(movement_group)
action_ifc.setKeyList(
    movement_group,
    [
        action_interface.ActionKey(1, tags.index("default")),
        action_interface.ActionKey(70, tags.index("jump")),
        action_interface.ActionKey(110, tags.index("default")),
        action_interface.ActionKey(120, tags.index("jump")),
        action_interface.ActionKey(126, tags.index("default")),
    ],
)
assert root_motion.preparation_state(manager, jump_b).state == root_motion.PREP_STALE
fallback_b = root_motion.prepare_clip(manager, jump_b)
assert fallback_b.root_policy == "ground_fallback"
assert any("Ground root motion was extracted instead" in item for item in fallback_b.warnings)
assert cmds.ls(fallback_b.export_root, uuid=True)[0] == canonical_uuid
assert cmds.getAttr(
    fallback_b.export_root + "." + root_motion.EXPORT_PREPARED_RANGES_ATTR
) != entries_before_invalid
action_ifc.setKeyList(movement_group, original_keys)
assert root_motion.preparation_state(manager, jump_b).state == root_motion.PREP_STALE

# A second Generator provides a later Ground range without changing Jump B's
# source identity or its forensic 1-180 generation fixture.
generator_c = cmds.motionMaker(character, addGenerator=True)[0]
path_c = cmds.motionMaker(generator_c, addPathLocator=True)[0]
action_c = cmds.motionMaker(generator_c, addActionStyle="basic_wolf")[0]
cmds.motionMaker(generator_c, avs=True)
for frame, z_value in ((180, 0.0), (240, 160.0)):
    cmds.setKeyframe(path_c, attribute="translateZ", time=frame, value=z_value)
interface_c = action_interface.NodeInterface(action_c)
group_c = interface_c.getActionGroupIndex("movement")
tags_c = interface_c.getActionTagNames(group_c)
interface_c.setKeyList(
    group_c, [action_interface.ActionKey(180, tags_c.index("default"))]
)
old_ranges_c = [index for index, _value in (interface_c.getTimeRangeItems() or [])]
if old_ranges_c:
    interface_c.removeTimeRanges(old_ranges_c)
interface_c.setTimeRange(180, 240, 0)
cmds.playbackOptions(maxTime=240, animationEndTime=240)
cmds.setAttr(generator + ".generatorEnabled", False)
cmds.setAttr(generator_c + ".generatorEnabled", True)
assert cmds.motionMaker(
    generator_c,
    generate=True,
    actionStyleIndex=0,
    startFrame=180,
    endFrame=240,
) is not False
ground_c = manager.add("Ground C", generator_c, action_c, 180, 200)
result_c = root_motion.prepare_clip(manager, ground_c)
assert result_c.root_policy == "ground"
assert result_c.export_root == result_b.export_root == result_a.export_root
assert len(root_motion._prepared_entries(result_c.export_root)) == 3
for frame, expected in ground_a_root.items():
    cmds.currentTime(frame)
    actual = cmds.xform(result_c.export_root, query=True, worldSpace=True, matrix=True)
    assert max(abs(a - b) for a, b in zip(actual, expected)) < 1.0e-8

# Rebase uses the existing rigid all-joint change of basis and does not alter A/C.
manager.set_rebase_start_root(jump_b, True)
assert root_motion.preparation_state(manager, jump_b).state == root_motion.PREP_STALE
rebased = root_motion.prepare_clip(manager, jump_b)
assert rebased.validation.passed and rebased.rebase_start_root
cmds.currentTime(jump_b.start_frame)
start_matrix = cmds.xform(rebased.export_root, query=True, worldSpace=True, matrix=True)
identity = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]
assert max(abs(a - b) for a, b in zip(start_matrix, identity)) < 1.0e-4
for frame, expected in ground_a_root.items():
    cmds.currentTime(frame)
    actual = cmds.xform(rebased.export_root, query=True, worldSpace=True, matrix=True)
    assert max(abs(a - b) for a, b in zip(actual, expected)) < 1.0e-8


# Short tag: no valid bout, warned Ground fallback Guide/Bake succeeds.
character, generator, _path, action, _visualization = build_case(
    "jump_root_short", 80, 100, end=180
)
manager = clip_manager.ClipManager()
short = manager.add("Short Jump", generator, action, 55, 130)
cmds.currentTime(42)
cmds.select(_path, replace=True)
short_selection = cmds.ls(selection=True, uuid=True)
short_result = root_motion.prepare_clip(manager, short)
assert short_result.root_policy == "ground_fallback"
assert short_result.validation.passed
assert any("no valid airborne" in item for item in short_result.warnings)
assert root_motion.find_character_export_roots(character)
assert cmds.currentTime(query=True) == 42
assert cmds.ls(selection=True, uuid=True) == short_selection


# Long tag: multiple valid traversals warn and fall back to Ground Guide/Bake.
character, generator, _path, action, _visualization = build_case(
    "jump_root_long", 60, 120, end=180
)
manager = clip_manager.ClipManager()
long_jump = manager.add("Long Jump", generator, action, 55, 130)
long_result = root_motion.prepare_clip(manager, long_jump)
assert long_result.root_policy == "ground_fallback"
assert long_result.validation.passed
assert any("multiple valid" in item for item in long_result.warnings)
assert root_motion.find_character_export_roots(character)


# Sloped Path proves terrain elevation and airborne excursion remain additive.
character, generator, _path, action, visualization = build_case(
    "jump_root_slope", 70, 110, path_y_end=36.0, end=180
)
manager = clip_manager.ClipManager()
slope = manager.add("Slope Jump", generator, action, 55, 130)
slope_result = root_motion.prepare_clip(manager, slope)
assert slope_result.root_policy == jump_root.POLICY_NAME
assert slope_result.validation.passed
assert slope_result.jump_bout is not None
offsets = dict(slope_result.jump_vertical_offsets)
max_slope_additivity_error = 0.0
for frame in root_motion.sample_times(slope.start_frame, slope.end_frame):
    cmds.currentTime(frame)
    root_y = cmds.xform(slope_result.export_root, q=True, ws=True, translation=True)[1]
    ground_y = cmds.xform(visualization, q=True, ws=True, translation=True)[1]
    error = abs((root_y - ground_y) - offsets.get(frame, 0.0))
    max_slope_additivity_error = max(max_slope_additivity_error, error)
assert max_slope_additivity_error <= root_motion.ROOT_TRANSLATION_TOLERANCE
for frame in (slope.start_frame, slope_result.jump_bout[0], slope_result.jump_bout[1], slope.end_frame):
    cmds.currentTime(frame)
    root_y = cmds.xform(slope_result.export_root, q=True, ws=True, translation=True)[1]
    ground_y = cmds.xform(visualization, q=True, ws=True, translation=True)[1]
    assert abs(root_y - ground_y) < root_motion.ROOT_TRANSLATION_TOLERANCE


# Ownership is strict: a standard Character whose authoritative paw no longer
# owns exactly two locator helpers must reject Jump analysis without fallback.
_torso, helper_pairs = jump_root.resolve_character_contract(character)
missing_helper = helper_pairs[0][0]
missing_paw = (cmds.listRelatives(missing_helper, parent=True, fullPath=True) or [""])[0]
original_list_relatives = jump_root.cmds.listRelatives


def list_relatives_without_one_helper(node, *args, **kwargs):
    result = original_list_relatives(node, *args, **kwargs)
    if (
        node == missing_paw
        and kwargs.get("children")
        and kwargs.get("fullPath")
    ):
        return [item for item in (result or []) if item != missing_helper]
    return result


jump_root.cmds.listRelatives = list_relatives_without_one_helper
try:
    jump_root.resolve_character_contract(character)
except jump_root.JumpRootError as exc:
    assert "helper ownership" in str(exc)
else:
    raise AssertionError("Missing paw helper unexpectedly passed ownership resolution")
finally:
    jump_root.cmds.listRelatives = original_list_relatives


print("JUMP_CANONICAL_BOUT", result_b.jump_bout)
print("JUMP_CANONICAL_PEAK", result_b.jump_peak)
print("JUMP_POSE_VALIDATION", result_b.validation)
print("JUMP_SLOPE_ADDITIVITY_ERROR", max_slope_additivity_error)
print("MOTIONMAKER_EXTENDED_JUMP_ROOT_SERVICE_OK")
