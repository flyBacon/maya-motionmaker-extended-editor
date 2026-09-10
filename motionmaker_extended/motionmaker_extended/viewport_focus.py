"""Instance-local, editing-aware focus return to Maya's last active viewport."""

from __future__ import annotations

import maya.cmds as cmds
from maya import OpenMayaUI as omui
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid, wrapInstance


def find_active_model_panel(cached="") -> str:
    """Resolve the focused/active modelPanel without hard-coding modelPanel4."""

    for query in (
        lambda: cmds.getPanel(withFocus=True),
        lambda: cmds.getPanel(underPointer=True),
    ):
        try:
            candidate = query() or ""
            if candidate and cmds.getPanel(typeOf=candidate) == "modelPanel":
                return candidate
        except Exception:
            pass
    panels = cmds.getPanel(type="modelPanel") or []
    for panel in panels:
        try:
            editor = cmds.modelPanel(panel, query=True, modelEditor=True)
            if editor and cmds.modelEditor(editor, query=True, activeView=True):
                return panel
        except Exception:
            continue
    if cached:
        try:
            if cmds.getPanel(typeOf=cached) == "modelPanel":
                return cached
        except Exception:
            pass
    try:
        visible = set(cmds.getPanel(visiblePanels=True) or [])
        for panel in panels:
            if panel in visible:
                return panel
    except Exception:
        pass
    return ""


def is_model_panel_widget(widget, panel="") -> bool:
    """Return whether a Qt focus widget lives inside the requested modelPanel."""

    if widget is None or not isValid(widget):
        return False
    panel = panel or find_active_model_panel()
    if not panel:
        return False
    try:
        control = cmds.modelPanel(panel, query=True, control=True) or panel
        pointer = omui.MQtUtil.findControl(control)
        viewport = wrapInstance(int(pointer), QtWidgets.QWidget) if pointer else None
        return bool(
            viewport is not None
            and isValid(viewport)
            and (widget is viewport or viewport.isAncestorOf(widget))
        )
    except Exception:
        return False


class ViewportFocusController(QtCore.QObject):
    """Coalesce deferred focus requests and never interrupt an active editor."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.last_panel = find_active_model_panel()
        self._generation = 0
        self._shutdown = False

    def request(self, delay_ms=0):
        if self._shutdown:
            return
        current = find_active_model_panel(self.last_panel)
        if current:
            self.last_panel = current
        self._generation += 1
        generation = self._generation
        QtCore.QTimer.singleShot(
            max(0, int(delay_ms)),
            lambda: self._apply(generation),
        )

    def _apply(self, generation):
        if self._shutdown or generation != self._generation:
            return
        if not isValid(self.owner) or QtWidgets.QApplication.activeModalWidget() is not None:
            return
        focus = QtWidgets.QApplication.focusWidget()
        if focus is not None and focus is not self.owner and not self.owner.isAncestorOf(focus):
            # The user deliberately moved elsewhere while this request waited.
            return
        if _is_editing_widget(focus):
            return
        table = getattr(self.owner, "table", None)
        if table is not None and table.state() == QtWidgets.QAbstractItemView.EditingState:
            return
        panel = find_active_model_panel(self.last_panel)
        if not panel:
            return
        self.last_panel = panel
        try:
            control = cmds.modelPanel(panel, query=True, control=True) or panel
            pointer = omui.MQtUtil.findControl(control)
            viewport = (
                wrapInstance(int(pointer), QtWidgets.QWidget)
                if pointer
                else None
            )
            # Maya's setFocus establishes the native panel focus. Explicit Qt
            # activation is also required for a floating Qt.Tool window: without
            # it, QTableWidget can continue consuming W/E/R/S even though Maya's
            # global hotkey layer sees the same key.
            cmds.setFocus(control)
            if viewport is not None and isValid(viewport):
                if focus is not None and isValid(focus):
                    focus.clearFocus()
                viewport.window().activateWindow()
                viewport.setFocus(QtCore.Qt.OtherFocusReason)
        except Exception:
            pass

    def shutdown(self):
        self._shutdown = True
        self._generation += 1


def _is_editing_widget(widget) -> bool:
    return isinstance(
        widget,
        (
            QtWidgets.QLineEdit,
            QtWidgets.QAbstractSpinBox,
            QtWidgets.QComboBox,
            QtWidgets.QMenu,
        ),
    )
