"""Generate two short, non-overlapping ranges in a disposable mayapy scene."""

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_generate_test", characterVersion=1
)[0]

generator_a = cmds.motionMaker(character, addGenerator=True)[0]
path_a = cmds.motionMaker(generator_a, addPathLocator=True)[0]
cmds.motionMaker(generator_a, addActionStyle="basic_wolf")

generator_b = cmds.motionMaker(character, addGenerator=True)[0]
path_b = cmds.motionMaker(generator_b, addPathLocator=True)[0]
cmds.motionMaker(generator_b, addActionStyle="basic_wolf")

cmds.setAttr(generator_a + ".generatorEnabled", True)
cmds.setAttr(generator_b + ".generatorEnabled", False)
result_a = cmds.motionMaker(generator_a, generate=True, asi=0, sf=1, ef=12)

cmds.setAttr(generator_a + ".generatorEnabled", False)
cmds.setAttr(generator_b + ".generatorEnabled", True)
result_b = cmds.motionMaker(generator_b, generate=True, asi=0, sf=21, ef=32)

assert result_a is not False
assert result_b is not False
starts_a = cmds.motionMaker(generator_a, info="generation_starts")
starts_b = cmds.motionMaker(generator_b, info="generation_starts")

print("EXPECTED_PATH_A", path_a)
print("EXPECTED_PATH_B", path_b)
print("GENERATION_STARTS", starts_a, starts_b)
print("MOTIONMAKER_EXTENDED_GENERATION_TARGETS_OK")
