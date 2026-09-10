"""Disposable production-skeleton, helper and object-set ownership test."""

import os
import sys

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export, generator_management


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

character_a = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="export_infra_a", characterVersion=1
)[0]
character_b = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="export_infra_b", characterVersion=1
)[0]

for character in (character_a, character_b):
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    assert not generator_management.normalize_character_visualizations(character) == ()
    assert generator_management.normalize_character_visualizations(character) == ()

discovery = character_export.discover_character_skeleton(character_a)
assert len(discovery.generated_joints) == 40
assert len(discovery.production_joints) == 56
assert len(discovery.extra_production_joints) == 16
assert len(discovery.skin_influences) == 46
assert len(discovery.skinned_meshes) == 5
assert len(discovery.contact_helpers) == 8
extra_names = {node.split("|")[-1].split(":")[-1] for node in discovery.extra_production_joints}
for name in ("c_jaw_01", "l_ear_01", "r_eye_02", "c_tail_09", "l_hand_02"):
    assert name in extra_names
assert all(
    cmds.nodeType((cmds.listRelatives(node, shapes=True, fullPath=True) or [""])[0])
    == "locator"
    for node in discovery.contact_helpers
)

root_a = cmds.createNode("joint", name="MME_TestA_ExportRoot")
root_b = cmds.createNode("joint", name="MME_TestB_ExportRoot")
animation_a = character_export.ensure_animation_export_set(character_a, root_a)
animation_a_again = character_export.ensure_animation_export_set(character_a, root_a)
animation_b = character_export.ensure_animation_export_set(character_b, root_b)
skeletal_a = character_export.ensure_skeletal_mesh_export_set(
    character_a, root_a, discovery.skinned_meshes
)
assert animation_a == animation_a_again
assert animation_a != animation_b
assert skeletal_a != animation_a
assert character_export.find_export_set(
    character_a, character_export.ANIMATION_SET_ROLE
) == animation_a

manual = cmds.sets(empty=True, name="MME_canine_AnimationExportSet")
character_export.ensure_animation_export_set(character_a, root_a)
assert cmds.objExists(manual)  # same-looking unmanaged sets are never claimed/deleted

print("MOTIONMAKER_EXTENDED_CHARACTER_EXPORT_INFRASTRUCTURE_OK")
