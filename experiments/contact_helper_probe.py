"""Read-only disposable probe for canine MotionMaker contact helpers."""

import json

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="mmehelperprobe", characterVersion=1
)[0]


def long(node):
    return (cmds.ls(node, long=True) or [node])[0]


contacts = []
indices = cmds.getAttr(character + ".contactJoints", multiIndices=True) or []
for index in indices:
    joint = (cmds.listConnections(
        f"{character}.contactJoints[{index}]", source=True, destination=False
    ) or [""])[0]
    shapes = []
    for destination in cmds.listConnections(
        joint + ".message", source=False, destination=True, shapes=True
    ) or []:
        if cmds.nodeType(destination) == "momaContactLocator":
            shapes.append(destination)
    for shape in shapes:
        transform = (cmds.listRelatives(shape, parent=True, fullPath=True) or [""])[0]
        contacts.append({
            "index": index,
            "joint": long(joint),
            "transform": long(transform),
            "shape": long(shape),
            "parent": (cmds.listRelatives(transform, parent=True, fullPath=True) or [""])[0],
            "rollMode": cmds.getAttr(shape + ".rollMode"),
            "incoming": cmds.listConnections(shape, source=True, destination=False, plugs=True) or [],
            "outgoing": cmds.listConnections(shape, source=False, destination=True, plugs=True) or [],
            "keyCount": cmds.keyframe(transform, query=True, keyframeCount=True) or 0,
        })

ordinary_helpers = []
for transform in cmds.listRelatives(
    character, allDescendents=True, fullPath=True, type="transform"
) or []:
    shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
    locator_shapes = [shape for shape in shapes if cmds.nodeType(shape) == "locator"]
    if not locator_shapes or "_contact" not in transform.split("|")[-1]:
        continue
    ordinary_helpers.append({
        "transform": long(transform),
        "shapes": [long(shape) for shape in locator_shapes],
        "parent": (cmds.listRelatives(transform, parent=True, fullPath=True) or [""])[0],
        "keyCount": cmds.keyframe(transform, query=True, keyframeCount=True) or 0,
    })

generator = (cmds.listRelatives(character, children=True, type="momaGenerator", fullPath=True) or [""])[0]
if not generator:
    generator = cmds.motionMaker(character, addGenerator=True)[0]
visualization = cmds.motionMaker(generator, avs=True)[0]
vis_shape = (cmds.listRelatives(visualization, shapes=True, fullPath=True) or [""])[0]
contact_children = cmds.attributeQuery("contactData", node=vis_shape, listChildren=True) or []

print(json.dumps({
    "character": long(character),
    "contactCount": len(contacts),
    "contacts": contacts,
    "ordinaryContactHelperCount": len(ordinary_helpers),
    "ordinaryContactHelpers": ordinary_helpers,
    "visualization": long(visualization),
    "visualizationShape": long(vis_shape),
    "contactDataIndices": cmds.getAttr(vis_shape + ".contactData", multiIndices=True) or [],
    "contactDataChildren": contact_children,
    "contactDataConnections": cmds.listConnections(
        vis_shape + ".contactData", source=True, destination=False, plugs=True
    ) or [],
}, indent=2))

cmds.file(new=True, force=True)
