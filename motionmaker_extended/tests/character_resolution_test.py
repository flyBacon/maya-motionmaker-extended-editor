"""Disposable Character Resolution mechanism and active-selection test."""

import os
import sys
import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
characters = [
    cmds.motionMaker(addCharacter="adsk_canine", namespace=f"resolution_{index}", characterVersion=1)[0]
    for index in range(2)
]
expected = {0: ("high", 2), 1: ("low", 2), 2: ("bounding box", 1), 3: ("none", 0)}
for character in characters:
    discovery = character_export.discover_character_skeleton(character)
    assert len(discovery.skinned_meshes) == 5
    for index, (label, count) in expected.items():
        cmds.setAttr(character + ".CharacterResolution", index)
        state = character_export.discover_character_resolution(character, discovery)
        assert state.index == index
        assert state.label == label
        assert len(state.active_meshes) == count
        assert len(state.relevant_mesh_inventory) == 5
        if index == 2:
            assert state.is_bounding_box
        if index == 3:
            assert state.is_none
assert set(character_export.character_identity(node) for node in characters).__len__() == 2
print("MOTIONMAKER_EXTENDED_CHARACTER_RESOLUTION_OK")
