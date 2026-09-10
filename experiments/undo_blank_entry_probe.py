"""Disposable producer-isolation probe for Maya blank undo entries.

Run with Maya 2027 mayapy.  Each candidate is placed after one sentinel edit;
one undo must restore that edit unless the candidate inserted an undo item.
"""

import os
import sys

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "motionmaker_extended")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import pose_keys


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="undo_blank_probe",
    characterVersion=1,
)[0]
probe = cmds.createNode("transform", name="undoBlankSentinel")


def inspect(label, callback):
    cmds.undoInfo(state=True)
    cmds.flushUndo()
    cmds.setAttr(probe + ".translateX", 1.0)
    before = str(cmds.undoInfo(query=True, undoName=True))
    callback()
    after = str(cmds.undoInfo(query=True, undoName=True))
    cmds.undo()
    restored_after_one = abs(cmds.getAttr(probe + ".translateX")) < 1.0e-10
    if not restored_after_one:
        cmds.undo()
    print(
        "UNDO_PROBE",
        label,
        "| before=",
        repr(before),
        "| after=",
        repr(after),
        "| sentinel_restored_after_one=",
        restored_after_one,
    )


def count_entries(label, callback, repeats=1):
    """Count undo calls required to reach the sentinel after callbacks."""

    cmds.undoInfo(state=True)
    cmds.flushUndo()
    cmds.setAttr(probe + ".translateX", 2.0)
    for _index in range(repeats):
        callback()
    undo_calls = 0
    while abs(cmds.getAttr(probe + ".translateX") - 2.0) < 1.0e-10:
        cmds.undo()
        undo_calls += 1
        if undo_calls > 100:
            raise RuntimeError("Undo probe exceeded safety limit.")
    print(
        "UNDO_COUNT",
        label,
        "| repeats=",
        repeats,
        "| blank_entries=",
        undo_calls - 1,
    )


inspect("currentTime query", lambda: cmds.currentTime(query=True))
inspect("playbackOptions query", lambda: cmds.playbackOptions(query=True, minTime=True))
inspect("ls selection query", lambda: cmds.ls(selection=True, long=True))
inspect("motionMaker info valid_clip", lambda: cmds.motionMaker(character, info="valid_clip"))
inspect("motionMaker info character", lambda: cmds.motionMaker(character, info="character"))
inspect("motionMaker info chardef_file", lambda: cmds.motionMaker(character, info="chardef_file"))
inspect("pose_keys.character_definition_key", lambda: pose_keys.character_definition_key(character))
inspect("pose_keys.clipboard_status", lambda: pose_keys.clipboard_status(character))
count_entries(
    "pose_keys.clipboard_status",
    lambda: pose_keys.clipboard_status(character),
    repeats=1,
)
count_entries(
    "pose_keys.clipboard_status",
    lambda: pose_keys.clipboard_status(character),
    repeats=5,
)

maya.standalone.uninitialize()
