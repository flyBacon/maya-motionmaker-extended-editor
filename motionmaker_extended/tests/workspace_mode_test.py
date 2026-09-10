"""Scene-wide transient Authoring/Export display and framing test."""

import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import (
    character_export,
    clip_manager,
    generator_management,
    reference_mesh,
    root_motion,
    workspace_mode,
)

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="workspace_mode", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = generator_management.ensure_generator_visualization(generator)[0]
rig = root_motion.ensure_character_export_rig(character)

# A light owned-group fixture proves reference visibility without rebuilding skin.
group = cmds.createNode("transform", name="WorkspaceModeReferenceGroup")
cmds.addAttr(group, longName=reference_mesh.REFERENCE_GROUP_MARKER_ATTR, attributeType="bool")
cmds.setAttr(group + "." + reference_mesh.REFERENCE_GROUP_MARKER_ATTR, True)
cmds.addAttr(group, longName=reference_mesh.REFERENCE_CHARACTER_UUID_ATTR, dataType="string")
cmds.setAttr(
    group + "." + reference_mesh.REFERENCE_CHARACTER_UUID_ATTR,
    character_export.character_identity(character),
    type="string",
)

# High + Skeleton On are deliberately non-default snapshots.
cmds.setAttr(character + ".CharacterResolution", 0)
cmds.setAttr(character + ".CharacterSkeleton", 0)
cmds.setAttr(visualization + ".visibility", True)
cmds.setAttr(rig.export_root + ".visibility", True)
cmds.setAttr(group + ".visibility", True)

controller = workspace_mode.WorkspaceModeController()
assert controller.mode == workspace_mode.AUTHORING
assert not cmds.getAttr(visualization + ".visibility")
assert not cmds.getAttr(rig.export_root + ".visibility")
assert not cmds.getAttr(group + ".visibility")
assert cmds.getAttr(character + ".CharacterResolution") == 0
assert cmds.getAttr(character + ".CharacterSkeleton") == 0

controller.set_mode(workspace_mode.EXPORT)
resolution_labels = cmds.attributeQuery(
    "CharacterResolution", node=character, listEnum=True
)[0].split(":")
skeleton_labels = cmds.attributeQuery(
    "CharacterSkeleton", node=character, listEnum=True
)[0].split(":")
assert resolution_labels[cmds.getAttr(character + ".CharacterResolution")].lower() == "none"
assert skeleton_labels[cmds.getAttr(character + ".CharacterSkeleton")].lower() == "off"
assert cmds.getAttr(character + ".visibility")
assert cmds.getAttr(visualization + ".visibility")
assert cmds.getAttr(rig.export_root + ".visibility")
assert all(
    cmds.getAttr(node + ".visibility")
    for node in [rig.export_root, *(node for _source, node in rig.joint_map)]
)
assert cmds.getAttr(group + ".visibility")

manager = clip_manager.ClipManager()
record = manager.add("Mode Frame", generator, action, 31, 130)
assert manager.focus(record, include_context=True) == (7.0, 154.0)
assert cmds.playbackOptions(query=True, minTime=True) == 7.0
assert manager.focus(record, include_context=False) == (31.0, 130.0)
assert cmds.playbackOptions(query=True, minTime=True) == 31.0
assert cmds.playbackOptions(query=True, maxTime=True) == 130.0
assert cmds.currentTime(query=True) == 31.0

controller.set_mode(workspace_mode.AUTHORING)
assert cmds.getAttr(character + ".CharacterResolution") == 0
assert cmds.getAttr(character + ".CharacterSkeleton") == 0
assert not cmds.getAttr(visualization + ".visibility")
assert not cmds.getAttr(rig.export_root + ".visibility")
assert not cmds.getAttr(group + ".visibility")

# Low is restored exactly too, and shutdown cannot leave Export state behind.
cmds.setAttr(character + ".CharacterResolution", 1)
cmds.setAttr(character + ".CharacterSkeleton", 1)
controller.set_mode(workspace_mode.EXPORT)
# Scene files must store the restored Authoring values even if the UI remains
# in Export Mode immediately after save.
with tempfile.TemporaryDirectory(prefix="mme_workspace_mode_") as directory:
    scene_path = os.path.join(directory, "workspace_mode.ma")
    cmds.file(rename=scene_path)
    cmds.file(save=True, type="mayaAscii", force=True)
    assert controller.is_export
    assert resolution_labels[cmds.getAttr(character + ".CharacterResolution")].lower() == "none"
    assert skeleton_labels[cmds.getAttr(character + ".CharacterSkeleton")].lower() == "off"
    controller.shutdown()
    assert cmds.getAttr(character + ".CharacterResolution") == 1
    assert cmds.getAttr(character + ".CharacterSkeleton") == 1
    cmds.file(scene_path, open=True, force=True)
    reopened = (cmds.ls(type="momaCharacter", long=True) or [""])[0]
    assert cmds.getAttr(reopened + ".CharacterResolution") == 1
    assert cmds.getAttr(reopened + ".CharacterSkeleton") == 1

print("MOTIONMAKER_EXTENDED_WORKSPACE_MODE_OK")
