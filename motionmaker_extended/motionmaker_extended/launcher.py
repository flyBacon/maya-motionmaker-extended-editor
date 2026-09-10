"""Public singleton lifecycle and persisted Maya workspace restoration."""
from __future__ import annotations

import maya.cmds as cmds
import maya.OpenMayaUI as omui
from PySide6 import QtWidgets
from shiboken6 import isValid, getCppPointer

from .editor import MotionMakerExtendedWindow, WINDOW_OBJECT_NAME, WINDOW_TITLE
from . import undo_safety

_WINDOW = None
_RESTORING = False
CONTROL_NAME = WINDOW_OBJECT_NAME + "WorkspaceControl"
RESTORE_SCRIPT = "import motionmaker_extended; motionmaker_extended.restore(from_ui_script=True)"
CLOSE_SCRIPT = "from motionmaker_extended import launcher; launcher._workspace_closed()"


def _live_window():
    return (_WINDOW is not None and isValid(_WINDOW)
            and not getattr(_WINDOW, "_extended_window_shutdown", False))


def _load_plugin():
    if not cmds.pluginInfo("motionMaker", query=True, loaded=True):
        cmds.loadPlugin("motionMaker")


def _new_window():
    global _WINDOW
    if _WINDOW is not None and isValid(_WINDOW):
        _WINDOW.shutdown()
        _WINDOW.deleteLater()
    window = MotionMakerExtendedWindow()
    _WINDOW = window
    window.destroyed.connect(lambda *_: _forget_window(window))
    return window


def restore(from_ui_script=False):
    """Attach once to Maya's restore parent, without editing the restoring host.

    The no-argument entry remains compatible with older saved uiScripts.
    No delayed raw Qt pointer is captured and no closed host is made visible.
    """
    global _RESTORING
    if _RESTORING:
        return _WINDOW if _live_window() else None
    if not cmds.workspaceControl(CONTROL_NAME, query=True, exists=True):
        return None
    if not cmds.workspaceControl(CONTROL_NAME, query=True, visible=True):
        return None
    parent = omui.MQtUtil.getCurrentParent() if from_ui_script else None
    parent = parent or omui.MQtUtil.findControl(CONTROL_NAME)
    if not parent:
        raise RuntimeError("MotionMaker Extended workspace restore parent is unavailable.")
    _RESTORING = True
    try:
        with undo_safety.preserve_recording_state():
            _load_plugin()
            window = _WINDOW if _live_window() else _new_window()
            if getattr(window, "_extended_workspace_parent", None) != int(parent):
                omui.MQtUtil.addWidgetToMayaLayout(int(getCppPointer(window)[0]), int(parent))
                window._extended_workspace_parent = int(parent)
            QtWidgets.QWidget.show(window)
            return window
    finally:
        _RESTORING = False


def _configure_control():
    # Migrate old saved callbacks only from explicit show(), not inside uiScript.
    cmds.workspaceControl(CONTROL_NAME, edit=True, uiScript=RESTORE_SCRIPT,
                          closeCommand=CLOSE_SCRIPT, checksPlugins=True,
                          requiredPlugin="motionMaker", loadImmediately=False)


def show(dockable=True, area="right", floating=False):
    """Show one Editor. Existing saved docking placement takes precedence."""
    with undo_safety.preserve_recording_state():
        _load_plugin()
        if not dockable:
            if _live_window():
                QtWidgets.QWidget.show(_WINDOW)
                _WINDOW.raise_()
                return _WINDOW
            window = _new_window()
            window.show(dockable=False)
            return window
        if cmds.workspaceControl(CONTROL_NAME, query=True, exists=True):
            _configure_control()
            # uiScript may execute during restore=True; restore() is idempotent.
            cmds.workspaceControl(CONTROL_NAME, edit=True, restore=True)
            window = restore()
        else:
            cmds.workspaceControl(CONTROL_NAME, label=WINDOW_TITLE, retain=True,
                                  loadImmediately=False, checksPlugins=True, floating=bool(floating),
                                  initialWidth=1000, initialHeight=820,
                                  requiredPlugin="motionMaker", uiScript=RESTORE_SCRIPT,
                                  closeCommand=CLOSE_SCRIPT)
            window = restore()
            if not floating:
                cmds.workspaceControl(CONTROL_NAME, edit=True, dockToMainWindow=(area, False))
        if window is None:
            raise RuntimeError("MotionMaker Extended workspace content was not built.")
        window.raise_()
        window.activateWindow()
        return window


def _workspace_closed():
    """Release callbacks and widgets; leave the hidden retained dock to Maya."""
    global _WINDOW
    window, _WINDOW = _WINDOW, None
    if window is not None and isValid(window):
        window.shutdown()
        window.deleteLater()


def close():
    """Close the dock and synchronously detach callbacks; safe to reopen."""
    if cmds.workspaceControl(CONTROL_NAME, query=True, exists=True):
        cmds.workspaceControl(CONTROL_NAME, edit=True, close=True)
    _workspace_closed()


def _forget_window(window):
    global _WINDOW
    # A queued destroy signal from an older widget cannot clear its replacement.
    if _WINDOW is window:
        _WINDOW = None


def _dock_workspace_control_right(window) -> str:
    """Dock as an independent full-height right-side workspaceControl."""

    control = window.objectName() + "WorkspaceControl"
    if not cmds.workspaceControl(control, query=True, exists=True):
        return ""
    try:
        # False is Maya's public "not tabbed" option. This keeps Extended out
        # of the Channel Box/Attribute Editor tab stack while retaining a
        # vertical, full-height right-side split.
        cmds.workspaceControl(
            control, edit=True, dockToMainWindow=("right", False)
        )
        cmds.workspaceControl(control, edit=True, restore=True)
        return control
    except Exception:
        # Headless/missing-main-window contexts are a supported no-op.
        return ""
