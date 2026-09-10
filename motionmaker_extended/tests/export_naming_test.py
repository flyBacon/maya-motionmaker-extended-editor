"""Canonical namespace token, clean basename and ownership-collision test."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, clip_manager, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

characters = [
    cmds.motionMaker(addCharacter="adsk_canine", namespace=namespace, characterVersion=1)[0]
    for namespace in ("naming_a", "naming_b")
]
rigs = [root_motion.ensure_character_export_rig(character) for character in characters]

for character, rig in zip(characters, rigs):
    namespace = cmds.getAttr(rig.export_root + "." + root_motion.EXPORT_NAMESPACE_ATTR)
    token = root_motion._identity_token(character_export.character_identity(character))[:12]
    assert namespace == "MMEExport_" + token
    assert rig.export_root.split("|")[-1] == namespace + ":root"
    pelvis = dict(rig.joint_map)[
        character_export.discover_character_skeleton(character).source_root
    ]
    assert pelvis.split("|")[-1] == namespace + ":c_pelvis"
    assert cmds.getAttr(
        rig.export_root + "." + root_motion.EXPORT_CHARACTER_UUID_ATTR
    ) == character_export.character_identity(character)

assert rigs[0].export_root.split(":", 1)[0] != rigs[1].export_root.split(":", 1)[0]

# Ownership survives arbitrary DAG rename because queries use markers/identity.
first_uuid = clip_manager.node_uuid(rigs[0].export_root)
renamed = cmds.rename(rigs[0].export_root, "userFacingTemporaryName")
assert root_motion.find_character_export_roots(characters[0])
restored = root_motion.ensure_character_export_rig(characters[0])
assert clip_manager.node_uuid(restored.export_root) == first_uuid
assert restored.export_root.split("|")[-1].endswith(":root")
assert renamed != restored.export_root

print("MOTIONMAKER_EXTENDED_EXPORT_NAMING_OK")
