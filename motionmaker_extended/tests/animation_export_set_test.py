"""Explicit complete AnimationExportSet and canonical root naming test."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, export_organization, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)


def make_character(namespace):
    return cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]


character_a = make_character("animation_set_a")
character_b = make_character("animation_set_b")
rig_a = root_motion.ensure_character_export_rig(character_a)
rig_b = root_motion.ensure_character_export_rig(character_b)
container_a = export_organization.find_export_container(character_a)
container_b = export_organization.find_export_container(character_b)
assert container_a and container_b and container_a != container_b
assert rig_a.export_root in export_organization.container_nodes(container_a)
assert rig_b.export_root in export_organization.container_nodes(container_b)
assert not (cmds.listRelatives(rig_a.export_root, parent=True) or [])
assert not (cmds.listRelatives(rig_b.export_root, parent=True) or [])

assert rig_a.export_root.split("|")[-1].endswith(":root")
assert rig_b.export_root.split("|")[-1].endswith(":root")
assert rig_a.export_root.split(":", 1)[0] != rig_b.export_root.split(":", 1)[0]

set_a = character_export.find_export_set(
    character_a, character_export.ANIMATION_SET_ROLE
)
members = cmds.ls(cmds.sets(set_a, query=True) or [], long=True) or []
expected = [rig_a.export_root, *(node for _source, node in rig_a.joint_map)]
assert len(members) == 57
assert set(cmds.ls(members, uuid=True) or []) == set(cmds.ls(expected, uuid=True) or [])
assert all(cmds.nodeType(node) == "joint" for node in members)

source_uuids = set(cmds.ls(
    character_export.discover_character_skeleton(character_a).production_joints,
    uuid=True,
) or [])
assert not source_uuids.intersection(cmds.ls(members, uuid=True) or [])

# Idempotent refresh and 0.12/0.12.1 root-name migration preserve root UUID.
root_uuid = cmds.ls(rig_a.export_root, uuid=True)[0]
legacy = cmds.rename(rig_a.export_root, "MME_canine_ExportRoot")
assert not legacy.split("|")[-1].endswith(":root")
migrated = root_motion.ensure_character_export_rig(character_a)
assert cmds.ls(migrated.export_root, uuid=True)[0] == root_uuid
assert migrated.export_root.split("|")[-1].endswith(":root")
members_after = cmds.ls(cmds.sets(set_a, query=True) or [], long=True) or []
assert len(members_after) == 57

set_b = character_export.find_export_set(
    character_b, character_export.ANIMATION_SET_ROLE
)
assert set_a != set_b
assert not set(cmds.ls(cmds.sets(set_a, query=True) or [], uuid=True) or []).intersection(
    cmds.ls(cmds.sets(set_b, query=True) or [], uuid=True) or []
)

print("MOTIONMAKER_EXTENDED_ANIMATION_EXPORT_SET_OK")
