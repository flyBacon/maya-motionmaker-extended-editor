"""Right-side workspaceControl anchoring uses public Maya docking flags."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import launcher


class Window:
    def objectName(self):
        return "DockTest"


calls = []
original_workspace = launcher.cmds.workspaceControl


def workspace(name, **kwargs):
    if kwargs.get("query") and kwargs.get("exists"):
        return name == "DockTestWorkspaceControl"
    calls.append((name, kwargs))
    return name


try:
    launcher.cmds.workspaceControl = workspace
    assert launcher._dock_workspace_control_right(Window()) == "DockTestWorkspaceControl"
    assert any(
        call[1].get("dockToMainWindow") == ("right", False) for call in calls
    )
    assert not any("tabToControl" in call[1] for call in calls)
finally:
    launcher.cmds.workspaceControl = original_workspace

print("MOTIONMAKER_EXTENDED_DOCK_POSITION_OK")
