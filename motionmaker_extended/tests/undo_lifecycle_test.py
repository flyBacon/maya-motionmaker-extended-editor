"""Undo recording remains usable while the Extended Editor is alive."""

import os
import sys

from PySide6 import QtWidgets


app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended.editor import _EmbeddedMOMAWindow
from motionmaker_extended import undo_safety


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.undoInfo(state=True)
cmds.flushUndo()

probe = cmds.createNode("transform", name="undoLifecycleProbe")
cmds.setAttr(probe + ".translateX", 3.0)
window = _EmbeddedMOMAWindow(parent=None)
app.processEvents()

# Maya 2027's shipped SystemRegistry turns stateWithoutFlush off before its
# native query and does not restore it when that query raises.  The Extended
# import-menu boundary must contain that failure without patching Autodesk.
native_motion_maker = cmds.motionMaker
registry_calls = [0]


def failing_registry_query(*args, **kwargs):
    if kwargs.get("rgi"):
        registry_calls[0] += 1
        raise RuntimeError("simulated native registry read failure")
    return native_motion_maker(*args, **kwargs)


try:
    cmds.motionMaker = failing_registry_query
    window.refresh_import_menu()
finally:
    cmds.motionMaker = native_motion_maker

assert registry_calls[0] == 1
assert undo_safety.recording_enabled() is True

# This is the user-facing regression: an edit made while the window remains
# open must enter Maya's queue and Cmd+Z/undo must restore it immediately.
cmds.setAttr(probe + ".translateX", 9.0)
cmds.undo()
assert abs(cmds.getAttr(probe + ".translateX") - 3.0) < 1.0e-10

# The guard preserves an intentionally disabled incoming state as well; it is
# not a global policy that forces Maya undo on.
cmds.undoInfo(stateWithoutFlush=False)
try:
    cmds.motionMaker = failing_registry_query
    window.refresh_import_menu()
finally:
    cmds.motionMaker = native_motion_maker
assert undo_safety.recording_enabled() is False
cmds.undoInfo(stateWithoutFlush=True)

window.shutdown()
window.close()
window.deleteLater()
app.processEvents()
maya.standalone.uninitialize()

print("MOTIONMAKER_EXTENDED_UNDO_LIFECYCLE_OK")
