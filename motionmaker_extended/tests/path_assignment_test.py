"""Disposable Generator Path reassignment and Extended Trail ownership test."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, motion_trails, path_management


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")

character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="extended_path_assign",
    characterVersion=1,
)[0]
generator_a = cmds.motionMaker(character, addGenerator=True)[0]
path_a = cmds.motionMaker(generator_a, addPathLocator=True)[0]
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]
generator_b = cmds.motionMaker(character, addGenerator=True)[0]
path_b = cmds.motionMaker(generator_b, addPathLocator=True)[0]
cmds.motionMaker(generator_b, addActionStyle="basic_wolf")

trail_a = motion_trails.create_path_motion_trail(path_a)
trail_a_uuid = cmds.ls(trail_a.node, uuid=True)[0]
manager = clip_manager.ClipManager()
record = manager.add("Uses live Generator Path", generator_a, action_a, 25, 124)
assert clip_manager.path_for_generator(manager.resolve(record).generator) == cmds.ls(
    path_a, long=True
)[0]

# Create-and-assign makes a new Path + one Extended trail. Clip metadata remains
# unchanged because it resolves the Generator's live pathController.
created = path_management.create_and_assign_path_locator(
    generator_a,
    create_motion_trail=True,
)
assert created.created
assert created.previous_path == cmds.ls(path_a, long=True)[0]
assert clip_manager.path_for_generator(generator_a) == created.path
assert clip_manager.path_for_generator(manager.resolve(record).generator) == created.path
assert len(motion_trails.find_path_motion_trails(created.path)) == 1
assert cmds.ls(motion_trails.find_path_motion_trails(created.path)[0].node, uuid=True)[0] != trail_a_uuid

# Assign an existing Path from B. Idempotent Trail creation must not duplicate
# either an existing Extended trail or a user-created manual trail.
manual_b = cmds.snapshot(path_b, motionTrail=True, startTime=1, endTime=10)
assigned = path_management.assign_path_locator(
    generator_a,
    path_b,
    create_motion_trail=True,
)
assert not assigned.created
assert assigned.previous_path == created.path
assert clip_manager.path_for_generator(generator_a) == cmds.ls(path_b, long=True)[0]
assert len(motion_trails.find_path_motion_trails(path_b)) == 1
path_management.assign_path_locator(generator_a, path_b, create_motion_trail=True)
assert len(motion_trails.find_path_motion_trails(path_b)) == 1
assert all(cmds.objExists(node) for node in manual_b)

# Toggle-off does not create from nothing, but an existing scene-wide trail
# continues to follow an explicitly assigned authoring Path.
path_c = cmds.motionMaker(generator_b, addPathLocator=True)[0]
assert motion_trails.find_path_motion_trails(path_c) == []
path_management.assign_path_locator(generator_a, path_c, create_motion_trail=False)
assert clip_manager.path_for_generator(generator_a) == cmds.ls(path_c, long=True)[0]
assert len(motion_trails.find_path_motion_trails(path_c)) == 1
assert len(motion_trails.find_extended_motion_trails()) == 1

print("MOTIONMAKER_EXTENDED_PATH_ASSIGNMENT_OK")
