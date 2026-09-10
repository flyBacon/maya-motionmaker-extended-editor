"""Mandatory Visualization creation and legacy normalization test."""

import os
import sys

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import generator_management


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="visualization_lifecycle", characterVersion=1
)[0]

legacy = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(legacy, addPathLocator=True)
assert not generator_management.generator_interface.NodeInterface(legacy).getVisualizationNode()
created = generator_management.normalize_character_visualizations(character)
assert len(created) == 1
assert generator_management.normalize_character_visualizations(character) == ()

modern, _path = generator_management.create_generator_setup(character)
visualization, was_created = generator_management.ensure_generator_visualization(modern)
assert visualization and not was_created
all_visualizations = cmds.ls(type="momaVisualization", long=True) or []
assert len(all_visualizations) == 2

print("MOTIONMAKER_EXTENDED_VISUALIZATION_LIFECYCLE_OK")
