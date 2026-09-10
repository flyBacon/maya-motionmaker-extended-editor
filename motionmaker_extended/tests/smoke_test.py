"""Run with Maya 2027 mayapy; creates only a disposable in-memory scene."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import introspection


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

character = cmds.motionMaker(addCharacter="adsk_canine", namespace="poc_smoke", characterVersion=1)[0]
generator0 = cmds.motionMaker(character, addGenerator=True)[0]
path0 = cmds.motionMaker(generator0, addPathLocator=True)[0]
cmds.motionMaker(generator0, addActionStyle="basic_wolf")

generator1 = cmds.motionMaker(character, addGenerator=True)[0]
path1 = cmds.motionMaker(generator1, addPathLocator=True)[0]
cmds.motionMaker(generator1, addActionStyle="basic_wolf")
cmds.setAttr(generator1 + ".generatorEnabled", False)

rows = introspection.inspect_character(character)
assert len(rows) == 2, rows
assert rows[0].stock_visible is True, rows
assert rows[1].stock_visible is False, rows
assert rows[0].enabled is True, rows
assert rows[1].enabled is False, rows
assert rows[0].path.endswith(path0.split("|")[-1]), rows
assert rows[1].path.endswith(path1.split("|")[-1]), rows
assert rows[0].action_styles, rows
assert rows[1].action_styles, rows
assert introspection.stock_visible_generator(character) == rows[0].node

print("MOTIONMAKER_EXTENDED_SMOKE_OK")
for row in rows:
    print(row)
