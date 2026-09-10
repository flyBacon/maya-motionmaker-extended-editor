"""Schema-1 container rename and unmanaged ownership isolation."""

import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, export_organization

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="container_migration", characterVersion=1
)[0]
identity = character_export.character_identity(character)

legacy = cmds.container(name="MME_canine_Export")
cmds.addAttr(
    legacy,
    longName=export_organization.LEGACY_CONTAINER_MARKER_ATTR,
    attributeType="bool",
)
cmds.setAttr(legacy + "." + export_organization.LEGACY_CONTAINER_MARKER_ATTR, True)
cmds.addAttr(
    legacy,
    longName=export_organization.CONTAINER_CHARACTER_UUID_ATTR,
    dataType="string",
)
cmds.setAttr(
    legacy + "." + export_organization.CONTAINER_CHARACTER_UUID_ATTR,
    identity,
    type="string",
)

unmanaged = cmds.container(name="MME_user_Export")
resolved = export_organization.find_extended_container(character)
assert resolved.rsplit("|", 1)[-1] == "MME_canine_Extended"
assert cmds.attributeQuery(
    export_organization.CONTAINER_MARKER_ATTR, node=resolved, exists=True
)
assert cmds.getAttr(resolved + "." + export_organization.CONTAINER_MARKER_ATTR)
assert cmds.getAttr(resolved + "." + export_organization.CONTAINER_SCHEMA_ATTR) == 2
assert cmds.objExists(unmanaged)
assert export_organization.find_extended_container(character) == resolved

print("MOTIONMAKER_EXTENDED_EXPORT_ORGANIZATION_OK")
