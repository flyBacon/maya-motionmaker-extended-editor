"""Official Game Exporter open route is side-effect limited to currentTime."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import game_exporter


calls = []
original_ensure = game_exporter._ensure_plugin
original_current_time = game_exporter.cmds.currentTime
original_window = game_exporter.cmds.window
original_show_window = game_exporter.cmds.showWindow
original_eval = game_exporter.mel.eval
game_exporter._ensure_plugin = lambda: calls.append("plugin")
game_exporter.cmds.currentTime = lambda value, edit=False: calls.append(
    ("currentTime", value, edit)
)
game_exporter.cmds.window = lambda name, exists=False: name == "gameExporterWindow" and exists
game_exporter.cmds.showWindow = lambda name: calls.append(("showWindow", name))
game_exporter.mel.eval = lambda command: calls.append(("mel", command))
try:
    assert game_exporter.open_game_exporter() == "gameExporterWindow"
finally:
    game_exporter._ensure_plugin = original_ensure
    game_exporter.cmds.currentTime = original_current_time
    game_exporter.cmds.window = original_window
    game_exporter.cmds.showWindow = original_show_window
    game_exporter.mel.eval = original_eval

assert calls[0] == "plugin"
assert ("currentTime", -1, True) in calls
assert any(
    isinstance(call, tuple)
    and call[0] == "mel"
    and "gameFbxExporter" in call[1]
    for call in calls
)
assert ("showWindow", "gameExporterWindow") in calls
print("MOTIONMAKER_EXTENDED_GAME_EXPORTER_OPEN_OK")
