"""A selected Clip must not let idle UI polling bury user undo commands."""

import os
import sys
import time

from PySide6 import QtWidgets


app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.editor import _EmbeddedMOMAWindow


def idle(seconds):
    deadline = time.monotonic() + float(seconds)
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.undoInfo(state=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine",
    namespace="undo_idle_test",
    characterVersion=1,
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]

cmds.select(character, replace=True)
window = _EmbeddedMOMAWindow(parent=None)
widget = ClipManagerWidget(window)
record = widget.manager.add("Undo Idle", generator, action, 25, 124)
widget.refresh()
widget._restore_selection(record.record_id)
idle(0.9)
assert widget.selected_record_id() == record.record_id
assert widget._pose_status_timer.isActive()

cube = cmds.polyCube(name="undoIdleCube")[0]

# Exercise the selected-Clip recurring callback directly. Five polls used to
# insert 70 blank native motionMaker-info entries above this edit.
cmds.flushUndo()
cmds.move(3.0, 0.0, 0.0, cube, relative=True)
for _index in range(5):
    widget._run_pose_keys_refresh()
cmds.undo()
assert abs(cmds.getAttr(cube + ".translateX")) < 1.0e-10

# Then exercise the real 750 ms Qt timer for more than two periods. A single
# undo must still reach each user move after the idle interval.
for distance in (5.0, -2.0):
    before = float(cmds.getAttr(cube + ".translateX"))
    cmds.move(distance, 0.0, 0.0, cube, relative=True)
    idle(5.0)
    assert cmds.undoInfo(query=True, state=True) is True
    assert cmds.undoInfo(query=True, stateWithoutFlush=True) is True
    cmds.undo()
    assert abs(cmds.getAttr(cube + ".translateX") - before) < 1.0e-10

widget.shutdown()
widget.close()
widget.deleteLater()
window.shutdown()
window.close()
window.deleteLater()
app.processEvents()
maya.standalone.uninitialize()

print("MOTIONMAKER_EXTENDED_UNDO_IDLE_POLLUTION_OK")
