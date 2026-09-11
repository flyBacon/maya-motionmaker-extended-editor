"""Qt implementation of MoMa Editor 補完計劃."""

from __future__ import annotations

import traceback

import maya.cmds as cmds
import maya.OpenMaya as om
from maya import OpenMayaUI as omui
from maya.app.general.mayaMixin import MayaQWidgetDockableMixin
from maya.plugin.motionMaker import nmcui
from maya.plugin.motionMaker.nmc import dcc_wrapper
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid, wrapInstance

from . import (
    clip_manager,
    clip_ui,
    character_export,
    generator_management,
    motion_trails,
    multigenerator,
    path_authoring,
    pose_keys,
    reference_mesh,
    undo_safety,
    viewport_focus,
)


WINDOW_OBJECT_NAME = "MoMaEditorCompletionProject"
WINDOW_TITLE = "MotionMaker Extended Editor"
SPLITTER_SETTINGS_ORGANIZATION = "MotionMakerExtended"
SPLITTER_SETTINGS_APPLICATION = "EditorLayout"
SPLITTER_STATE_KEY = "mainVerticalSplitterState"
DEFAULT_SPLITTER_SIZES = (560, 260)


def maya_main_window() -> QtWidgets.QWidget | None:
    pointer = omui.MQtUtil.mainWindow()
    return wrapInstance(int(pointer), QtWidgets.QWidget) if pointer else None


class _EmbeddedMOMAWindow(nmcui.MOMAWindow):
    """Stock editor host with an instance-local multi-Generator adapter.

    This class does not alter nmcui.MOMAWindow.instance. It exists only so the
    embedded copy can own isolated settings, local routing, and deterministic
    callback cleanup.
    """

    def __init__(self, parent=None):
        self._extended_shutdown = False
        self._extended_refresh_pending = False
        self._extended_selection_restore_blocked = False
        self._extended_last_character_node = ""
        self._extended_pending_character_node = ""
        self._extended_pending_selection_node = ""
        self._extended_pending_structure_refresh = False
        self._extended_scene_callbacks = []
        # Loading an existing Character builds Autodesk SystemRegistry objects.
        # Maya 2027's shipped exception path can leave stateWithoutFlush=False;
        # contain that native leak at this instance-local integration boundary.
        with undo_safety.preserve_recording_state():
            super().__init__(parent=parent)
        self.setWindowFlags(QtCore.Qt.Widget)
        self.setWindowTitle("Autodesk MotionMaker")

    def _setupSceneCallbacks(self):
        # MOMAWindow.__init__ dispatches here after its view/model/widget graph exists.
        # Adapt that one view before Autodesk performs its first scene load.
        multigenerator.install_outliner_adapter(self.outliner_view)
        # Autodesk's stock SelectionChanged callback clears the outliner whenever
        # selection does not resolve to a Character. Graph Editor key selection
        # is one such event and the ensuing QModel deselection removes the Path
        # object from Maya selection. Keep all other stock callbacks, but replace
        # that loader only for this embedded instance.
        self._scene_callbacks = _create_nonselection_scene_callbacks(self)
        self._extended_scene_callbacks = [
            om.MEventMessage.addEventCallback(
                "SelectionChanged", _extended_selection_changed, self
            ),
            om.MDGMessage.addNodeAddedCallback(
                _extended_structure_changed, "momaGenerator", self
            ),
            om.MDGMessage.addNodeRemovedCallback(
                _extended_structure_changed, "momaGenerator", self
            ),
        ]

        with undo_safety.preserve_recording_state():
            dcc_wrapper.load_characters_from_selection(self)
            multigenerator.synchronize_loaded_characters(self)
            self._normalize_loaded_visualizations()
            self._remember_loaded_character()
            self.enforce_min_outliner_width()

    def refresh_import_menu(self):
        """Populate Autodesk's menu without allowing registry undo-state leaks."""

        with undo_safety.preserve_recording_state():
            return super().refresh_import_menu()

    def _getGenerators(self):
        """Route stock Generator toolbar actions to selection, then first fallback."""

        if not self.outliner_view:
            return []
        return multigenerator.selected_or_fallback_generators(self.outliner_view)

    def add_standard_character(self, character_name=None, character_version=None):
        """Run Autodesk import, then add trails only to this import's new Paths."""

        before = {
            character_export.character_identity(node)
            for node in cmds.ls(type="momaCharacter", long=True) or []
        }
        with undo_safety.preserve_recording_state():
            super().add_standard_character(
                character_name=character_name,
                character_version=character_version,
            )
        trail_visible = bool(
            getattr(
                self.outliner_view,
                "_motionmaker_extended_motion_trail_visible",
                True,
            )
        )

        for character in cmds.ls(type="momaCharacter", long=True) or []:
            identity = character_export.character_identity(character)
            if identity in before:
                continue
            try:
                pose_keys.ensure_initial_pose_snapshot(character)
            except Exception as exc:
                cmds.warning(
                    "MotionMaker Extended created the Character, but could not "
                    f"capture its fresh Initial Pose: {exc}"
                )
            try:
                character_object = dcc_wrapper.create_character_object_from_scene_node(
                    character
                )
                multigenerator.extend_character(character_object)
                for generator in character_object.generators:
                    generator_node = dcc_wrapper.node_name_from_nmc_object(generator)
                    generator_management.ensure_generator_visualization(generator_node)
                    path = clip_manager.path_for_generator(generator_node)
                    if path:
                        path_authoring.configure_created_path(path)
                        motion_trails.create_path_motion_trail(path)
                        motion_trails.set_extended_motion_trail_visibility(
                            trail_visible
                        )
            except Exception as exc:
                cmds.warning(
                    "MotionMaker Extended created the Character, but could not "
                    f"complete Visualization/Path authoring setup: {exc}"
                )
            try:
                prepared = reference_mesh.prepare_character(character)
                print(
                    "[MOTION MAKER EXTENDED] Initial Reference Mesh prepared:",
                    character,
                    "| resolution =",
                    prepared.resolution_label,
                    "| meshes =",
                    len(prepared.prepared_meshes),
                )
                clip_widget = getattr(
                    self.outliner_view,
                    "_motionmaker_extended_clip_widget",
                    None,
                )
                if clip_widget is not None and isValid(clip_widget):
                    clip_widget._workspace_mode.refresh()
                    clip_widget.schedule_refresh()
            except Exception as exc:
                # Reference bootstrap is intentionally independent of Autodesk
                # Character creation. BBox/None or a malformed skin must never
                # roll back the successfully imported authoring Character.
                cmds.warning(
                    "MotionMaker Extended created the Character, but automatic "
                    f"Reference Mesh preparation did not complete: {exc}. Use "
                    "Maintenance > Rebuild Reference Mesh after resolving it."
                )

    def _normalize_loaded_visualizations(self):
        """Add missing mandatory infrastructure without touching generated data."""

        for character in self.outliner_view.get_characters() or []:
            node = dcc_wrapper.node_name_from_nmc_object(character)
            if not node or not cmds.objExists(node):
                continue
            try:
                created = generator_management.normalize_character_visualizations(node)
                pose_keys.ensure_initial_pose_snapshot(node)
                if created:
                    cmds.warning(
                        "MotionMaker Extended added missing Visualization node(s). "
                        "Regenerate affected Clips before Extract Root Motion: "
                        + ", ".join(created)
                    )
            except Exception as exc:
                cmds.warning(
                    f"MotionMaker Extended could not normalize Visualizations for {node}: {exc}"
                )

    def ensure_character_context(self, character_node, selection_node=""):
        """Restore a Clip/scene node's owning Character before selecting a row."""

        if self._extended_shutdown or not character_node:
            return False
        with undo_safety.preserve_recording_state():
            loaded = multigenerator.ensure_character_loaded(
                self.outliner_view,
                character_node,
            )
        if loaded:
            self._normalize_loaded_visualizations()
            self._extended_last_character_node = (
                cmds.ls(character_node, long=True) or [character_node]
            )[0]
            if selection_node:
                multigenerator.select_scene_node(self.outliner_view, selection_node)
        return loaded

    def _remember_loaded_character(self):
        characters = list(self.outliner_view.get_characters())
        if not characters:
            return
        node = dcc_wrapper.node_name_from_nmc_object(characters[0])
        if node and cmds.objExists(node):
            self._extended_last_character_node = (cmds.ls(node, long=True) or [node])[0]

    def schedule_multigenerator_refresh(
        self,
        character_node="",
        selection_node="",
        structure_changed=True,
    ):
        if self._extended_shutdown or self._extended_refresh_pending:
            if character_node:
                self._extended_pending_character_node = character_node
            if selection_node:
                self._extended_pending_selection_node = selection_node
            self._extended_pending_structure_refresh = (
                self._extended_pending_structure_refresh or structure_changed
            )
            return
        self._extended_pending_character_node = character_node
        self._extended_pending_selection_node = selection_node
        self._extended_pending_structure_refresh = bool(structure_changed)
        self._extended_refresh_pending = True
        QtCore.QTimer.singleShot(0, self._refresh_multigenerator_model)

    @QtCore.Slot()
    def _refresh_multigenerator_model(self):
        self._extended_refresh_pending = False
        if self._extended_shutdown or not isValid(self):
            return
        try:
            with undo_safety.preserve_recording_state():
                scene_selection = cmds.ls(selection=True, long=True) or []
                character_node = self._extended_pending_character_node
                selection_node = self._extended_pending_selection_node
                structure_changed = self._extended_pending_structure_refresh
                self._extended_pending_character_node = ""
                self._extended_pending_selection_node = ""
                self._extended_pending_structure_refresh = False
                if not character_node:
                    for node in scene_selection:
                        character_node = multigenerator.owning_character_from_scene_node(node)
                        if character_node:
                            selection_node = node
                            break
                if not character_node:
                    last = self._extended_last_character_node
                    if last and cmds.objExists(last):
                        character_node = last

                if character_node and (
                    structure_changed
                    or not multigenerator.is_character_loaded(
                        self.outliner_view, character_node
                    )
                ):
                    self.ensure_character_context(character_node)
                elif structure_changed and not character_node:
                    multigenerator.synchronize_loaded_characters(self)
                self._remember_loaded_character()
                # Proxy invalidation repairs Autodesk's silently-appended child rows
                # but can clear the current QModelIndex. Restore the one matching an
                # actual Maya scene selection without inventing a new selection.
                candidates = ([selection_node] if selection_node else []) + scene_selection
                for node in candidates:
                    if multigenerator.is_scene_node_selected(self.outliner_view, node):
                        break
                    if multigenerator.select_scene_node(self.outliner_view, node):
                        break
        except Exception:
            cmds.warning("MotionMaker Extended model refresh failed:\n" + traceback.format_exc())

    def restore_state_and_geometry(self):
        self._settings = QtCore.QSettings("MotionMakerExtended", "EmbeddedAutodeskEditor")
        super().restore_state_and_geometry()

    def shutdown(self):
        if self._extended_shutdown:
            return
        self._extended_shutdown = True

        try:
            if self.outliner_view is not None:
                shield_manager = getattr(
                    self.outliner_view, "_motionmaker_extended_row_shields", None
                )
                if shield_manager is not None:
                    shield_manager.shutdown()
                self.outliner_view.clear(force=True)
        finally:
            for callback in self._extended_scene_callbacks:
                try:
                    om.MMessage.removeCallback(callback)
                except Exception:
                    pass
            self._extended_scene_callbacks = []
            callbacks = getattr(self, "_scene_callbacks", [])
            if callbacks:
                self._removeSceneCallbacks()

    def dockCloseEventTriggered(self):
        # Do not execute Autodesk's implementation: it clears the global stock
        # MOMAWindow.instance, which this embedded instance does not own.
        self.shutdown()


class ExtendedControls(clip_ui.ClipManagerWidget):
    """Scene-persistent Animation Clip Manager beneath Autodesk's Editor."""


class MotionMakerExtendedWindow(MayaQWidgetDockableMixin, QtWidgets.QMainWindow):
    """Dockable Maya window containing the stock Editor and extension panel."""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._extended_window_shutdown = False
        self.setObjectName(WINDOW_OBJECT_NAME)
        self.setWindowTitle(WINDOW_TITLE)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

        self.stock_editor = _EmbeddedMOMAWindow(parent=self)
        self.extended_controls = ExtendedControls(self.stock_editor, parent=self)

        # The embedded stock button is the only owner of Autodesk's scoped
        # Generate shortcut. Disable it only on this instance. The local event
        # filter also covers the modelPanel to which Clip navigation returns
        # focus, while leaving Graph Editor and a separate Stock Editor alone.
        self.stock_editor.generate_motion_button.setShortcut(QtGui.QKeySequence())
        self._generate_key_filter = _GenerateSelectedKeyFilter(self)
        self._generate_key_filter.start()

        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.stock_editor)
        self.splitter.addWidget(self.extended_controls)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes(list(DEFAULT_SPLITTER_SIZES))
        self.setCentralWidget(self.splitter)
        self._splitter_settings = QtCore.QSettings(
            SPLITTER_SETTINGS_ORGANIZATION, SPLITTER_SETTINGS_APPLICATION
        )
        self._restore_splitter_state()
        self.splitter.splitterMoved.connect(self._save_splitter_state)

        self.resize(1260, 820)
        self.setMinimumSize(850, 580)

    def _restore_splitter_state(self):
        """Restore the user layout, retaining the established default on bad data."""

        state = self._splitter_settings.value(SPLITTER_STATE_KEY)
        if state is None:
            return False
        try:
            if not isinstance(state, QtCore.QByteArray):
                state = QtCore.QByteArray(state)
            if state.isEmpty() or not self.splitter.restoreState(state):
                self.splitter.setSizes(list(DEFAULT_SPLITTER_SIZES))
                return False
        except (TypeError, ValueError, RuntimeError):
            self.splitter.setSizes(list(DEFAULT_SPLITTER_SIZES))
            return False
        return True

    @QtCore.Slot(int, int)
    def _save_splitter_state(self, _position=0, _index=0):
        """Persist UI-only geometry immediately when the handle is dragged."""

        self._splitter_settings.setValue(
            SPLITTER_STATE_KEY, self.splitter.saveState()
        )
        self._splitter_settings.sync()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def dockCloseEventTriggered(self):
        """Maya workspaceControl close hook; detach callbacks before deletion."""

        self.shutdown()
        self.deleteLater()

    def shutdown(self):
        if self._extended_window_shutdown:
            return
        self._extended_window_shutdown = True
        app = QtWidgets.QApplication.instance()
        if app is not None and self._generate_key_filter is not None:
            self._generate_key_filter.shutdown()
            self._generate_key_filter = None
        self.extended_controls.shutdown()
        self.stock_editor.shutdown()


class _GenerateSelectedKeyFilter(QtCore.QObject):
    """Route Alt+G only in this window or its active authoring viewport."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._shutdown = False

    def start(self):
        # A QApplication Python filter forces PySide to wrap *every* native
        # QObject (including startup QtWebEngine internals) before our guard.
        # Listen only on the focused QWidget; retain the existing routing rules.
        self._watched = None
        app = QtWidgets.QApplication.instance()
        app.focusChanged.connect(self._focus_changed)
        self._focus_changed(None, app.focusWidget())

    def _focus_changed(self, old, new):
        previous = getattr(self, "_watched", None)
        if previous is not None and isValid(previous):
            previous.removeEventFilter(self)
        self._watched = None
        if not self._shutdown and isinstance(new, QtWidgets.QWidget) and isValid(new):
            new.installEventFilter(self)
            self._watched = new

    def eventFilter(self, watched, event):
        if self._shutdown or event.type() not in (
            QtCore.QEvent.ShortcutOverride,
            QtCore.QEvent.KeyPress,
        ):
            return False
        if event.key() != QtCore.Qt.Key_G:
            return False
        modifiers = event.modifiers() & (
            QtCore.Qt.ShiftModifier
            | QtCore.Qt.ControlModifier
            | QtCore.Qt.AltModifier
            | QtCore.Qt.MetaModifier
        )
        if modifiers != QtCore.Qt.AltModifier or not self._should_route():
            return False
        event.accept()
        if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
            self.window.extended_controls.generate_selected()
        return True

    def _should_route(self):
        if not isValid(self.window) or not self.window.isVisible():
            return False
        if QtWidgets.QApplication.activeModalWidget() is not None:
            return False
        controls = self.window.extended_controls
        if controls.selected_record() is None:
            return False
        focus = QtWidgets.QApplication.focusWidget()
        if viewport_focus._is_editing_widget(focus):
            return False
        if controls.table.state() == QtWidgets.QAbstractItemView.EditingState:
            return False
        if focus is self.window or (focus is not None and self.window.isAncestorOf(focus)):
            return True
        panel = controls._viewport_focus.last_panel
        return viewport_focus.is_model_panel_widget(focus, panel)

    def shutdown(self):
        self._shutdown = True
        self._focus_changed(None, None)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            try:
                app.focusChanged.disconnect(self._focus_changed)
            except (RuntimeError, TypeError):
                pass
        self.window = None


def _create_nonselection_scene_callbacks(ui_layer):
    """Mirror Autodesk scene callbacks except its destructive selection loader."""

    return [
        om.MDGMessage.addTimeChangeCallback(dcc_wrapper.playing_callback, ui_layer),
        om.MEventMessage.addEventCallback(
            "playbackRangeChanged", dcc_wrapper.playback_range_changed, ui_layer
        ),
        om.MEventMessage.addEventCallback(
            "playbackRangeSliderChanged", dcc_wrapper.playback_range_changed, ui_layer
        ),
        om.MSceneMessage.addCallback(
            om.MSceneMessage.kAfterOpen, dcc_wrapper.scene_op_clear, ui_layer
        ),
        om.MSceneMessage.addCallback(
            om.MSceneMessage.kAfterNew, dcc_wrapper.scene_op_clear, ui_layer
        ),
        om.MEventMessage.addEventCallback(
            "timeUnitChanged", dcc_wrapper.time_unit_changed, ui_layer
        ),
    ]


def _extended_selection_changed(*args):
    """Follow explicit MotionMaker object selection; ignore Graph/key selection."""

    ui_layer = args[-1] if args else None
    if (
        ui_layer is not None
        and isValid(ui_layer)
        and not getattr(ui_layer, "_extended_selection_restore_blocked", False)
        and not getattr(ui_layer, "selection_callback_blocked", False)
    ):
        for node in cmds.ls(selection=True, long=True) or []:
            character_node = multigenerator.owning_character_from_scene_node(node)
            if character_node:
                ui_layer.schedule_multigenerator_refresh(
                    character_node,
                    node,
                    structure_changed=False,
                )
                return
        # Empty selection, animation curves and Graph Editor key selection do
        # not mean the current authoring Character should be unloaded.


def _extended_structure_changed(*args):
    ui_layer = args[-1] if args else None
    if ui_layer is not None and isValid(ui_layer):
        ui_layer.schedule_multigenerator_refresh(structure_changed=True)
