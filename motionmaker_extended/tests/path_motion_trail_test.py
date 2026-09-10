"""Disposable Extended-owned Path Motion Trail ownership/range tests."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import (
    clip_manager,
    export_organization,
    generator_management,
    motion_trails,
)


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
cmds.playbackOptions(minTime=1, maxTime=240)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_trail_test", characterVersion=1
)[0]
generator_a, path_a = generator_management.create_generator_setup(
    character, create_motion_trail=True
)
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]
generator_b, path_b = generator_management.create_generator_setup(
    character, create_motion_trail=True
)
action_b = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]
generator_legacy, path_legacy = generator_management.create_generator_setup(
    character, create_motion_trail=False
)
action_legacy = cmds.motionMaker(generator_legacy, addActionStyle="basic_wolf")[0]

trail_a = motion_trails.find_path_motion_trails(path_a)
trail_b = motion_trails.find_path_motion_trails(path_b)
# The compatibility flag now controls visibility only. Creating the legacy
# setup with False still retargets/consolidates the one trail, then hides it.
trail_legacy = motion_trails.find_path_motion_trails(path_legacy)
assert trail_a == [] and trail_b == [] and len(trail_legacy) == 1
trail_b = trail_legacy[0]
assert len(motion_trails.find_extended_motion_trails()) == 1
container = export_organization.find_extended_container(character)
assert container.rsplit("|", 1)[-1] == "MME_canine_Extended"
members = export_organization.container_nodes(container)
assert trail_b.node in members and trail_b.handle in members
assert path_legacy not in members
assert cmds.getAttr(f"{trail_b.node}.{motion_trails.MARKER_ATTR}") is True
assert cmds.isConnected(
    f"{path_legacy}.message", f"{trail_b.node}.{motion_trails.OWNER_ATTR}"
)
assert not motion_trails.extended_motion_trail_visible()

# A manually-created trail must never be mistaken for ours.
manual_results = cmds.snapshot(
    path_b,
    motionTrail=True,
    startTime=1,
    endTime=100,
    increment=1,
    offsetParentMatrix=True,
)
manual_node = next(item for item in manual_results if cmds.nodeType(item) == "motionTrail")
assert not cmds.attributeQuery(motion_trails.MARKER_ATTR, node=manual_node, exists=True)
assert motion_trails.find_path_motion_trails(path_b) == []
assert manual_node not in export_organization.container_nodes(container)

# Updating A retargets the one Extended trail; the manual B trail is untouched.
old_trail_node = trail_b.node
old_trail_uuid = cmds.ls(old_trail_node, uuid=True)[0]
trail_a = motion_trails.update_path_motion_trails(path_a, 10, 20)[0]
assert not motion_trails.extended_motion_trail_visible()
motion_trails.set_extended_motion_trail_visibility(True)
assert motion_trails.extended_motion_trail_visible()
assert cmds.ls(trail_a.node, uuid=True)[0] != old_trail_uuid
trail_a_uuid = cmds.ls(trail_a.node, uuid=True)[0]
assert cmds.getAttr(trail_a.node + ".startTime") == 10.0
assert cmds.getAttr(trail_a.node + ".endTime") == 20.0
assert cmds.getAttr(manual_node + ".startTime") == 1.0
assert cmds.getAttr(manual_node + ".endTime") == 100.0
assert motion_trails.find_path_motion_trails(path_b) == []
assert len(motion_trails.find_extended_motion_trails()) == 1

# Ownership survives a normal Path rename because it is graph-based, not name-based.
path_a = cmds.rename(path_a, "path_walk")
assert [item.node for item in motion_trails.find_path_motion_trails(path_a)] == [trail_a.node]

manager = clip_manager.ClipManager()
clip_a = manager.add("Walk", generator_a, action_a, 25, 36)   # reserved 1-60
clip_b = manager.add("Turn", generator_b, action_b, 85, 96)  # reserved 61-120
clip_legacy = manager.add(
    "Legacy Path", generator_legacy, action_legacy, 145, 156
)  # reserved 121-180

# Focus B dynamically retargets the one trail to the complete reserved range.
manager.focus(clip_b)
trail_b = motion_trails.find_path_motion_trails(path_b)[0]
assert cmds.playbackOptions(query=True, minTime=True) == 61.0
assert cmds.playbackOptions(query=True, maxTime=True) == 120.0
assert cmds.currentTime(query=True) == 85.0
assert cmds.getAttr(trail_b.node + ".startTime") == 61.0
assert cmds.getAttr(trail_b.node + ".endTime") == 120.0
assert cmds.ls(trail_b.node, uuid=True)[0] != trail_a_uuid
assert cmds.getAttr(manual_node + ".startTime") == 1.0
assert cmds.getAttr(manual_node + ".endTime") == 100.0

# A legacy Path focuses normally and inherits the one dynamic Extended trail.
manager.focus(clip_legacy)
assert cmds.playbackOptions(query=True, minTime=True) == 121.0
assert cmds.playbackOptions(query=True, maxTime=True) == 180.0
assert cmds.currentTime(query=True) == 145.0
trail_legacy = motion_trails.find_path_motion_trails(path_legacy)[0]
assert len(motion_trails.find_extended_motion_trails()) == 1

# Generate remains independent: no framing, current-time, or trail-range update.
cmds.snapshot(trail_legacy.node, edit=True, startTime=300, endTime=350)
cmds.playbackOptions(minTime=500, maxTime=700)
cmds.currentTime(555)
captured = {}


def fake_motion_maker(generator, **kwargs):
    captured["generator"] = generator
    captured.update(kwargs)
    return ["mock-success"]


assert manager.generate(clip_b, command=fake_motion_maker) == ["mock-success"]
assert captured["sf"] == 85.0 and captured["ef"] == 96.0
assert cmds.playbackOptions(query=True, minTime=True) == 500.0
assert cmds.playbackOptions(query=True, maxTime=True) == 700.0
assert cmds.currentTime(query=True) == 555.0
assert cmds.getAttr(trail_legacy.node + ".startTime") == 300.0
assert cmds.getAttr(trail_legacy.node + ".endTime") == 350.0

# Deleting the owned Path follows Maya's native snapshot lifecycle; A's handle,
# Extended trail, and manual trail disappear while B remains intact.
legacy_handle = trail_legacy.handle
cmds.delete(path_legacy)
for deleted in (trail_legacy.node, legacy_handle):
    assert not cmds.objExists(deleted)
assert cmds.objExists(manual_node)
assert manager.status(clip_legacy) == "Missing Path Locator"

# Simulate an orphan produced by 0.9.0's node-only deletion. The next normal
# create must remove that disconnected canonical handle before rebuilding.
leaked = motion_trails.create_path_motion_trail(path_a, 1, 20)
leaked_handle_uuid = cmds.ls(leaked.handle, uuid=True)[0]
cmds.delete(leaked.node)
assert cmds.objExists(leaked.handle)
recovered = motion_trails.create_path_motion_trail(path_b, 1, 20)
assert leaked_handle_uuid not in (cmds.ls(type="transform", uuid=True) or [])
assert cmds.objExists(recovered.handle)

# Repeated retarget must not leak Outliner-visible motionTrail handles. This is
# the real Maya lifecycle boundary that node-only deletion failed to clean.
for index in range(8):
    target = path_a if index % 2 == 0 else path_b
    motion_trails.create_path_motion_trail(target, 1, 20)
extended_handles = []
for shape in cmds.ls(type="motionTrailShape", long=True) or []:
    parent = cmds.listRelatives(shape, parent=True, fullPath=True) or []
    if parent and parent[0].split("|")[-1].split(":")[-1].startswith(
        "extendedMotionTrail"
    ):
        extended_handles.append(parent[0])
assert len(set(extended_handles)) == 1, extended_handles
assert extended_handles[0].split("|")[-1].split(":")[-1] == "extendedMotionTrail"
assert len(motion_trails.find_extended_motion_trails()) == 1

print("MOTIONMAKER_EXTENDED_PATH_MOTION_TRAIL_OK")
