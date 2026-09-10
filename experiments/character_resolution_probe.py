"""Read-only disposable probe for MotionMaker Character Resolution geometry."""

import os
import sys

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motionmaker_extended")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import character_export


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="resolution_probe",
    characterVersion=1,
)[0]
character = cmds.ls(character, long=True)[0]
discovery = character_export.discover_character_skeleton(character)

attribute = character + ".CharacterResolution"
print("CHARACTER", character)
print("ENUM", cmds.attributeQuery("CharacterResolution", node=character, listEnum=True))
print("DESTINATIONS", cmds.listConnections(attribute, source=False, destination=True, plugs=True))


def effective_visibility(transform):
    chain = [transform]
    current = transform
    while True:
        parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
        if not parents:
            break
        current = parents[0]
        chain.append(current)
    values = []
    for node in chain:
        plug = node + ".visibility"
        values.append((node, bool(cmds.getAttr(plug)), cmds.listConnections(plug, source=True, destination=False, plugs=True) or []))
    return all(value for _node, value, _source in values), values


for value in range(4):
    cmds.setAttr(attribute, value)
    cmds.dgdirty(allPlugs=True)
    print("\nRESOLUTION", value, cmds.getAttr(attribute, asString=True))
    for mesh, skin in discovery.mesh_skin_clusters:
        visible, chain = effective_visibility(mesh)
        print("MESH", mesh, "SKIN", skin, "EFFECTIVE", visible)
        print("  VIS_CHAIN", chain)

print("MOTIONMAKER_EXTENDED_CHARACTER_RESOLUTION_PROBE_OK")
