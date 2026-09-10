"""Maya 2027 explicit Time Slider selection/copy probe (no mouse injection).

The global ``$gPlayBackSlider`` is not constructed by maya.standalone. Maya's
shipped common UI helper documents that ``timeControl(rangeArray=True)`` adds
one to the upper bound, while Stock MotionMaker itself deliberately queries the
inclusive playbackOptions selectionStartTime/selectionEndTime pair. This probe
uses that same Stock route and proves 10..20 becomes exactly 11 native poses.
"""

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="time_selection_probe", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
interface = node_interface.NodeInterface(generator)

cmds.playbackOptions(
    selectionStartTime=10,
    selectionEndTime=20,
    selectionVisible=True,
)
assert cmds.playbackOptions(query=True, selectionVisible=True)
assert cmds.playbackOptions(query=True, selectionStartTime=True) == 10
assert cmds.playbackOptions(query=True, selectionEndTime=True) == 20
interface.copyToClipboard()
assert cmds.motionMaker(character, info="valid_clip") == [11]

cmds.playbackOptions(selectionVisible=False)
cmds.currentTime(37)
interface.copyToClipboard()
assert cmds.motionMaker(character, info="valid_clip") == [1]

print(
    "MOTIONMAKER_EXTENDED_TIME_SLIDER_SELECTION_PROBE_OK",
    "selected=10..20 inclusive poses=11",
    "unselected=current 37 poses=1",
    "timeControl raw upper bound is exclusive per shipped getCurrentPlayRange(inclusive=True)",
)
