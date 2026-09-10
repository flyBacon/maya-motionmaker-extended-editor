"""Disposable Extended new-Character automatic Motion Trail test."""

import os
import sys

from PySide6 import QtCore, QtWidgets


app = QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import (
    clip_manager,
    generator_management,
    motion_trails,
    pose_keys,
    reference_mesh,
)
from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.editor import _EmbeddedMOMAWindow


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")

window = _EmbeddedMOMAWindow(parent=None)
clip_widget = ClipManagerWidget(window)
assert clip_widget.create_trail_checkbox.isChecked()
assert not cmds.ls(type="momaCharacter")

window.add_standard_character(
    character_name="adsk_canine",
    character_version=1,
)
event_loop = QtCore.QEventLoop()
QtCore.QTimer.singleShot(200, event_loop.quit)
event_loop.exec()

characters = cmds.ls(type="momaCharacter", long=True) or []
assert len(characters) == 1
generators = cmds.listRelatives(
    characters[0],
    children=True,
    fullPath=True,
    type="momaGenerator",
) or []
assert len(generators) == 1
path = clip_manager.path_for_generator(generators[0])
assert path
visualization, created = generator_management.ensure_generator_visualization(generators[0])
assert visualization and not created
trails = motion_trails.find_path_motion_trails(path)
assert len(trails) == 1
assert motion_trails.create_path_motion_trail(path).node == trails[0].node
reference = reference_mesh.reference_mesh_status(characters[0])
assert reference.group and not reference.stale
assert pose_keys.initial_pose_source(characters[0]) == "fresh Character Initial Pose snapshot"
for channel in ("rotateX", "rotateY", "rotateZ", "scaleX", "scaleY", "scaleZ", "visibility"):
    assert not cmds.getAttr(f"{path}.{channel}", keyable=True), channel

# The same referenced asset can preserve its source-node UUID. A second import
# is distinguished by reference-instance UUID and receives its own mandatory
# initial Visualization rather than being mistaken for the first Character.
window.add_standard_character(
    character_name="adsk_canine",
    character_version=1,
)
second_loop = QtCore.QEventLoop()
QtCore.QTimer.singleShot(200, second_loop.quit)
second_loop.exec()
characters = cmds.ls(type="momaCharacter", long=True) or []
assert len(characters) == 2
for imported_character in characters:
    imported_generators = cmds.listRelatives(
        imported_character, children=True, fullPath=True, type="momaGenerator"
    ) or []
    assert len(imported_generators) == 1
    imported_visualization, was_created = (
        generator_management.ensure_generator_visualization(imported_generators[0])
    )
    assert imported_visualization and not was_created
    imported_reference = reference_mesh.reference_mesh_status(imported_character)
    assert imported_reference.group and not imported_reference.stale
    assert (
        pose_keys.initial_pose_source(imported_character)
        == "fresh Character Initial Pose snapshot"
    )

clip_widget.shutdown()
clip_widget.close()
clip_widget.deleteLater()
window.shutdown()
window.close()
window.deleteLater()
app.processEvents()

print("MOTIONMAKER_EXTENDED_CHARACTER_CREATION_TRAIL_OK")
