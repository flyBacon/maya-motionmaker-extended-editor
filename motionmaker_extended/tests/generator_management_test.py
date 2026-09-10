"""Disposable lifecycle test for Extended Generator setup management."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from maya.plugin.motionMaker.nmc import dcc_wrapper
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface
from motionmaker_extended import generator_management, multigenerator


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_manage_test", characterVersion=1
)[0]

# The service always creates Generator + Path and deliberately adds no Action Style.
generator_a, path_a = generator_management.create_generator_setup(character)
visualization_a, created_a = generator_management.ensure_generator_visualization(generator_a)
assert not created_a
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]

generator_b, path_b = generator_management.create_generator_setup(character)
visualization_b, created_b = generator_management.ensure_generator_visualization(generator_b)
assert visualization_b and not created_b
assert cmds.ls(generator_interface.NodeInterface(generator_b).getPathControl(), long=True)[0] == path_b
assert generator_interface.NodeInterface(generator_b).getActionStylesIndices() == []
for channel in ("rotateX", "rotateY", "rotateZ", "scaleX", "scaleY", "scaleZ", "visibility"):
    assert not cmds.getAttr(f"{path_b}.{channel}", keyable=True), channel
assert cmds.getAttr(f"{path_b}.translateX", keyable=True)
action_b = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]
assert len(cmds.ls(type="momaVisualization", long=True) or []) == 2

generator_c, path_c = generator_management.create_generator_setup(character)
visualization_c, created_c = generator_management.ensure_generator_visualization(generator_c)
assert visualization_c and not created_c
assert len(
    [
        node
        for node in (cmds.listRelatives(character, children=True, path=True) or [])
        if cmds.nodeType(node) == "momaGenerator"
    ]
) == 3

# Autodesk's existing delegate rename path is valid for an Extended Generator object.
character_object = dcc_wrapper.create_character_object_from_scene_node(character)
multigenerator.extend_character(character_object)
generator_b_object = next(
    item
    for item in character_object.generators
    if dcc_wrapper.node_name_from_nmc_object(item).endswith(generator_b.split("|")[-1])
)
renamed_b = dcc_wrapper.rename_generator_node(generator_b_object, "generator_turnLeft")
generator_b = renamed_b
assert cmds.objExists(generator_b)
assert cmds.ls(generator_interface.NodeInterface(generator_b).getPathControl(), long=True)[0] == path_b

# Delete B: its exclusive Path and Visualization are explicitly cleaned; native
# MotionMaker removes its Action Control. A and C must remain untouched.
plan_b = generator_management.plan_generator_deletion(generator_b)
assert plan_b.path == path_b
assert plan_b.visualization == visualization_b
assert action_b in plan_b.action_controls
assert not plan_b.preserved_nodes
generator_management.delete_generator_setup(plan_b)

for deleted in (generator_b, path_b, action_b, visualization_b):
    assert not cmds.objExists(deleted), deleted
for survivor in (generator_a, path_a, action_a, generator_c, path_c):
    assert cmds.objExists(survivor), survivor

# One Maya undo restores the entire setup deletion.
cmds.undo()
for restored in (generator_b, path_b, action_b, visualization_b):
    assert cmds.objExists(restored), restored
generator_management.delete_generator_setup(generator_b)

# A Path reused by another Generator is preserved rather than treated as owned.
generator_interface.NodeInterface(generator_c).setPathControl(path_a)
plan_c = generator_management.plan_generator_deletion(generator_c)
assert plan_c.path == path_a
assert any(item.node == path_a and "shared" in item.reason for item in plan_c.preserved_nodes)
generator_management.delete_generator_setup(plan_c)
assert cmds.objExists(generator_a)
assert cmds.objExists(path_a)
assert cmds.objExists(action_a)
assert not cmds.objExists(generator_c)

# The now-unconnected original C Path was abandoned when C was reassigned; it is
# intentionally outside the deletion plan and proves we do not delete by naming.
assert cmds.objExists(path_c)

# Keep the stock Editor's minimum viable Character structure intact.
try:
    generator_management.plan_generator_deletion(generator_a)
except generator_management.GeneratorManagementError as exc:
    assert "last Generator" in str(exc)
else:
    raise AssertionError("The last Generator was not protected")

print("MOTIONMAKER_EXTENDED_GENERATOR_MANAGEMENT_OK")
