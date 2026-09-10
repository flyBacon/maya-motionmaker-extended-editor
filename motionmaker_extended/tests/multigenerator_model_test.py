"""Disposable mayapy test for multi-Generator object loading and routing."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from maya.plugin.motionMaker.nmc import dcc_wrapper
from motionmaker_extended import multigenerator


class FakeView:
    """Only the selection surface used by the instance-local routing functions."""

    def __init__(self, character):
        self.character = character
        self.selected_generators = []
        self.selected_characters = []

    def get_selected_generators(self):
        return list(self.selected_generators)

    def get_selected_characters(self):
        return list(self.selected_characters)

    def get_characters(self):
        return [self.character]

    def selectedIndexes(self):
        return []


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

character_node = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_model_test", characterVersion=1
)[0]
generator_a = cmds.motionMaker(character_node, addGenerator=True)[0]
path_a = cmds.motionMaker(generator_a, addPathLocator=True)[0]
cmds.motionMaker(generator_a, addActionStyle="basic_wolf")

generator_b = cmds.motionMaker(character_node, addGenerator=True)[0]
path_b = cmds.motionMaker(generator_b, addPathLocator=True)[0]
cmds.motionMaker(generator_b, addActionStyle="basic_wolf")

# Autodesk's unmodified loader remains intentionally restricted.
character = dcc_wrapper.create_character_object_from_scene_node(character_node)
assert len(character.generators) == 1

# The local compatibility layer appends B with its own Path and Action Styles.
assert multigenerator.extend_character(character) is True
assert multigenerator.extend_character(character) is False
assert len(character.generators) == 2
assert [len(generator.action_styles) for generator in character.generators] == [1, 1]
assert dcc_wrapper.node_name_from_nmc_object(character.generators[0].path_locator).endswith(
    path_a.split("|")[-1]
)
assert dcc_wrapper.node_name_from_nmc_object(character.generators[1].path_locator).endswith(
    path_b.split("|")[-1]
)

# Explicit Generator selection wins; Character/no selection falls back to A.
view = FakeView(character)
view.selected_generators = [character.generators[1]]
assert multigenerator.selected_or_fallback_generators(view) == [character.generators[1]]

view.selected_generators = []
view.selected_characters = [character]
assert multigenerator.selected_or_fallback_generators(view) == [character.generators[0]]

view.selected_characters = []
assert multigenerator.selected_or_fallback_generators(view) == [character.generators[0]]

# Autodesk's existing explicit-Generator Action Style implementation changes B only.
added_style = dcc_wrapper.add_action_style(
    action_style_name="basic_wolf", generator=character.generators[1], ui_layer=None
)
assert len(character.generators[0].action_styles) == 1
assert len(character.generators[1].action_styles) == 2
character.generators[1].remove_action_style(added_style)
assert len(character.generators[0].action_styles) == 1
assert len(character.generators[1].action_styles) == 1

# A newly created Generator can be appended without rebuilding existing objects.
generator_c = cmds.motionMaker(character_node, addGenerator=True)[0]
path_c = cmds.motionMaker(generator_c, addPathLocator=True)[0]
cmds.motionMaker(generator_c, addActionStyle="basic_wolf")
assert multigenerator.extend_character(character) is True
assert len(character.generators) == 3
assert dcc_wrapper.node_name_from_nmc_object(character.generators[2].path_locator).endswith(
    path_c.split("|")[-1]
)

# Importing the local adapter did not alter Autodesk's module-level loader.
fresh_stock_character = dcc_wrapper.create_character_object_from_scene_node(character_node)
assert len(fresh_stock_character.generators) == 1

print("MOTIONMAKER_EXTENDED_MULTIGENERATOR_MODEL_OK")
