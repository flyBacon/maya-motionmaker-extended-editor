"""Instance-local modelPanel presentation for Authoring/Export modes."""

from __future__ import annotations

from dataclasses import dataclass

import maya.cmds as cmds

from . import viewport_focus


@dataclass(frozen=True)
class ModelPanelSnapshot:
    panel: str
    editor: str
    display_appearance: str
    wireframe_on_shaded: bool
    joint_xray: bool


class ViewportDisplayController:
    """Apply convenience defaults and restore every touched modelPanel on close."""

    def __init__(self):
        self._snapshots: dict[str, ModelPanelSnapshot] = {}
        self._last_panel = ""
        self._shutdown = False

    def apply_authoring(self) -> bool:
        return self._apply("smoothShaded")

    def apply_export(self) -> bool:
        return self._apply("wireframe")

    def _apply(self, appearance: str) -> bool:
        if self._shutdown:
            return False
        panel = viewport_focus.find_active_model_panel(self._last_panel)
        if not panel:
            return False
        try:
            editor = cmds.modelPanel(panel, query=True, modelEditor=True) or ""
            if not editor or not cmds.modelEditor(editor, query=True, exists=True):
                return False
            self._last_panel = panel
            if panel not in self._snapshots:
                self._snapshots[panel] = ModelPanelSnapshot(
                    panel=panel,
                    editor=editor,
                    display_appearance=str(
                        cmds.modelEditor(editor, query=True, displayAppearance=True)
                    ),
                    wireframe_on_shaded=bool(
                        cmds.modelEditor(editor, query=True, wireframeOnShaded=True)
                    ),
                    joint_xray=bool(
                        cmds.modelEditor(editor, query=True, jointXray=True)
                    ),
                )
            cmds.modelEditor(
                editor,
                edit=True,
                displayAppearance=appearance,
                wireframeOnShaded=True,
                jointXray=True,
            )
            return True
        except Exception:
            return False

    def shutdown(self):
        if self._shutdown:
            return
        for snapshot in self._snapshots.values():
            try:
                if not cmds.modelEditor(snapshot.editor, query=True, exists=True):
                    continue
                cmds.modelEditor(
                    snapshot.editor,
                    edit=True,
                    displayAppearance=snapshot.display_appearance,
                    wireframeOnShaded=snapshot.wireframe_on_shaded,
                    jointXray=snapshot.joint_xray,
                )
            except Exception:
                pass
        self._snapshots.clear()
        self._shutdown = True
