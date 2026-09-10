"""Instance-local multi-Generator compatibility for Autodesk's MotionMaker UI.

Nothing in this module changes Autodesk's installed files or module globals.  The
adapter is installed only on the OutlinerView owned by MotionMaker Extended.
"""

from __future__ import annotations

from functools import partial
from types import MethodType

import maya.cmds as cmds
from maya.plugin.motionMaker import delegates, nmc, settings
from maya.plugin.motionMaker.nmc import dcc_wrapper
from maya.plugin.motionMaker.nodes.momacharacter import node_interface as character_interface
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from . import clip_manager as clip_service
from . import generator_management, path_management, undo_safety


SAFE_MOUSE_DEFER_MS = 100


def extend_character(character) -> bool:
    """Append every missing direct Generator to an Autodesk Character object."""

    character_node = dcc_wrapper.node_name_from_nmc_object(character)
    if not character_node or not cmds.objExists(character_node):
        return False

    existing = {
        _long_name(dcc_wrapper.node_name_from_nmc_object(generator))
        for generator in character.generators
        if generator.scene_node
    }
    changed = False
    for generator_node in character_interface.NodeInterface(character_node).getGeneratorNodes() or []:
        generator_node = _long_name(generator_node)
        if generator_node in existing:
            continue
        character.generators.append(_create_generator(character, character_node, generator_node))
        existing.add(generator_node)
        changed = True
    return changed


def synchronize_loaded_characters(ui_layer) -> bool:
    """Repair Autodesk-loaded Character objects and reload only when they changed."""

    characters = list(ui_layer.outliner_view.get_characters())
    changed = False
    for character in characters:
        changed = extend_character(character) or changed
    if changed:
        ui_layer.outliner_view.load_characters(characters)
    if characters:
        # Autodesk's selection callback may reload an already-complete Character.
        # Descendants are appended without row signals on every such reload, so the
        # proxy must be invalidated even when no new Generator object was required.
        _refresh_proxy_and_expansion(ui_layer.outliner_view)
    return changed


def install_outliner_adapter(view) -> None:
    """Install local routing methods and a local delegate on one view instance."""

    if getattr(view, "_motionmaker_extended_adapter", False):
        return

    view.get_generator = MethodType(_get_generator, view)
    view.get_generator_node = MethodType(_get_generator_node, view)
    view.get_all_generator_nodes_try_selection = MethodType(
        _get_all_generator_nodes_try_selection, view
    )
    view.generator_for_character_action = MethodType(_generator_for_character_action, view)
    view.add_generator_setup = MethodType(_add_generator_setup, view)
    view.delete_generator_setup = MethodType(_delete_generator_setup, view)
    view.assign_path_locator_setup = MethodType(_assign_path_locator_setup, view)
    view.create_and_assign_path_locator_setup = MethodType(
        _create_and_assign_path_locator_setup,
        view,
    )

    old_delegate = view.outliner_delegate
    view.outliner_delegate = MultiGeneratorOutlinerDelegate(view, ui_layer=view.ui_layer)
    view.setItemDelegateForColumn(0, view.outliner_delegate)
    old_delegate.deleteLater()
    view._motionmaker_extended_mouse_adapter = GeneratorMouseAdapter(view)
    view.viewport().installEventFilter(view._motionmaker_extended_mouse_adapter)
    view._motionmaker_extended_row_shields = GeneratorRowShieldManager(
        view, view._motionmaker_extended_mouse_adapter
    )
    view._motionmaker_extended_adapter = True


def selected_context_generators(view) -> list:
    """Return distinct Generators explicitly represented by the current selection."""

    generators = list(view.get_selected_generators())
    for item in _selected_nmc_items(view):
        generator = None
        if item.item_type == settings.PATH_LOCATOR:
            generator = item.generator
        elif item.item_type == settings.ACTION_STYLE:
            generator = item.generator
        if generator is not None:
            generators.append(generator)
    return _unique_objects(generators)


def selected_or_fallback_generators(view) -> list:
    """Resolve selected Generators, otherwise the first Generator per Character."""

    selected = selected_context_generators(view)
    if selected:
        return selected

    selected_characters = view.get_selected_characters()
    characters = selected_characters or view.get_characters()
    return [character.generators[0] for character in characters if character.generators]


class MultiGeneratorOutlinerDelegate(delegates.OutlinerDelegate):
    """Adds local Generator setup controls without changing Autodesk's delegate."""

    def paint_generator(self, painter, option, index, nmc_item):
        super().paint_generator(painter, option, index, nmc_item)
        if self.is_hovered or self.is_selected:
            renderer = (
                self.add_action_style_selected_renderer
                if self.is_selected
                else self.add_action_style_renderer
            )
            painter.drawPixmap(
                self.column_two_rect.topLeft(), renderer.pixmap(self.column_two_rect.size())
            )

    def button_clicked(self, event, option, column, model_item):
        item = model_item.nmc_item
        if item.item_type == settings.PATH_LOCATOR:
            if column == 1 and option.rect.contains(event.pos()):
                self._show_path_locator_menu(item, event.pos())
            elif column == 2 and option.rect.contains(event.pos()):
                self.view.create_and_assign_path_locator_setup(item.generator)
            return

        if item.item_type == settings.GENERATOR and column == 2:
            if option.rect.contains(event.pos()):
                self._show_action_style_menu(item, event.pos())
            return

        if item.item_type == settings.CHARACTER and column == 2:
            if option.rect.contains(event.pos()):
                self.view.add_generator_setup(item)
            return

        return super().button_clicked(event, option, column, model_item)

    def _show_path_locator_menu(self, path_locator, position):
        current = _long_name(dcc_wrapper.get_path_locator(path_locator.generator))
        menu = QtWidgets.QMenu(self.view)
        available = dcc_wrapper.get_available_path_locators() or []
        for path in sorted(available, key=lambda value: value.split("|")[-1].lower()):
            path = _long_name(path)
            action = QtGui.QAction(path.split("|")[-1], menu)
            action.setCheckable(True)
            action.setChecked(path == current)
            action.setToolTip(path)
            action.triggered.connect(
                partial(
                    _path_assignment_action_triggered,
                    self.view,
                    path_locator.generator,
                    path,
                )
            )
            menu.addAction(action)
        if not available:
            empty = menu.addAction("No Path Locators available")
            empty.setEnabled(False)
        menu.exec_(self.view.viewport().mapToGlobal(position))

    def _show_action_style_menu(self, generator, position):
        with undo_safety.preserve_recording_state():
            registry = dcc_wrapper.CharacterRegistry()
            names = registry.get_action_styles(generator.character.character_name)
        menu = QtWidgets.QMenu(self.view)
        for name in names:
            action = QtGui.QAction(name, menu)
            action.triggered.connect(partial(self.view.add_action_style, generator, name))
            menu.addAction(action)
        menu.exec_(self.view.viewport().mapToGlobal(position))


def _path_assignment_action_triggered(view, generator, path, _checked=False):
    view.assign_path_locator_setup(generator, path)


class GeneratorMouseAdapter(QtCore.QObject):
    """Bypass Autodesk's first-Generator-only mouse path for Generator rows.

    Direct Qt model selection is stable with multiple Generators, while Maya 2027's
    stock Outliner mouse path crashes natively on a secondary Generator.  This
    event filter belongs to one Extended viewport and translates only Generator
    row input into the same stable model operations.
    """

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self._pending_action = None
        self._shutdown = False

    def eventFilter(self, watched, event):
        if self._shutdown or not isValid(self.view):
            return False
        if watched is not self.view.viewport():
            return False

        event_type = event.type()
        if event_type == QtCore.QEvent.Leave:
            self.view.hovered_index = None
            self.view.viewport().update()
            if self.view.motion_editor:
                self.view.motion_editor.hover_overlay.clear_hover()
            return False

        mouse_types = (
            QtCore.QEvent.MouseMove,
            QtCore.QEvent.MouseButtonPress,
            QtCore.QEvent.MouseButtonRelease,
            QtCore.QEvent.MouseButtonDblClick,
            QtCore.QEvent.ContextMenu,
        )
        if event_type not in mouse_types:
            return False

        # A zero-delay callback created during mouse press can still run before
        # the operating system sends mouse release. Maya 2027 crashes if the
        # secondary-Generator selection changes in that interval, so queue the
        # operation from release itself.
        if event_type == QtCore.QEvent.MouseButtonRelease and self._pending_action:
            action = self._pending_action
            self._pending_action = None
            QtCore.QTimer.singleShot(SAFE_MOUSE_DEFER_MS, action)
            return True

        position = event.position().toPoint()
        proxy_index = self.view.indexAt(position)
        if not proxy_index.isValid():
            return False
        source_index = self.view.proxy_model.mapToSource(proxy_index)
        model_item = self.view.source_model.itemFromIndex(source_index)
        if not model_item or not model_item.nmc_item:
            return False

        item = model_item.nmc_item
        column_one, column_two = self._column_rects(proxy_index)

        if item.item_type == settings.CHARACTER:
            if event_type == QtCore.QEvent.MouseMove and column_two.contains(position):
                QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), "Add Generator + Path Locator")
                return True
            if event_type == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                if column_two.contains(position):
                    self._pending_action = partial(self.view.add_generator_setup, item)
                    return True
            if event_type == QtCore.QEvent.MouseButtonRelease and column_two.contains(position):
                return True
            return False

        if item.item_type != settings.GENERATOR:
            return False

        if event_type == QtCore.QEvent.ContextMenu:
            return True

        if event_type == QtCore.QEvent.MouseMove:
            # Avoid Autodesk's hover overlay path for secondary Generators. The
            # selected state remains painted normally after the safe release.
            self.view.hovered_index = None
            self.view.viewport().update()
            if self.view.motion_editor:
                # The stock Motion View hover overlay is not needed on a Generator
                # row and participates in the unsafe secondary-Generator mouse path.
                self.view.motion_editor.hover_overlay.clear_hover()
            tooltip = ""
            if column_two.contains(position):
                tooltip = "Add Action Style"
            elif not column_one.contains(position):
                tooltip = "Double-click to rename; right-click for Generator actions"
            if tooltip:
                QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), tooltip)
            return True

        if event_type == QtCore.QEvent.MouseButtonPress:
            if event.button() == QtCore.Qt.RightButton:
                persistent = QtCore.QPersistentModelIndex(proxy_index)
                global_position = self.view.viewport().mapToGlobal(position)
                self._pending_action = partial(
                    self._show_generator_menu, item, persistent, global_position
                )
                return True
            if event.button() != QtCore.Qt.LeftButton:
                return True
            if column_two.contains(position):
                self._pending_action = partial(
                    self.view.outliner_delegate._show_action_style_menu,
                    item,
                    position,
                )
                return True
            if self._is_disclosure_click(proxy_index, position):
                persistent = QtCore.QPersistentModelIndex(proxy_index)
                expanded = self.view.isExpanded(proxy_index)
                self._pending_action = partial(
                    self._set_expanded, persistent, not expanded
                )
                return True
            persistent = QtCore.QPersistentModelIndex(proxy_index)
            self._pending_action = partial(self._select, persistent)
            return True

        if event_type == QtCore.QEvent.MouseButtonDblClick:
            if event.button() == QtCore.Qt.LeftButton and not column_two.contains(position):
                persistent = QtCore.QPersistentModelIndex(proxy_index)
                self._pending_action = partial(self._begin_rename, persistent)
            return True

        if event_type == QtCore.QEvent.MouseButtonRelease:
            return True

        return False

    def _select(self, persistent_index):
        if self._shutdown or not isValid(self.view):
            return
        proxy_index = QtCore.QModelIndex(persistent_index)
        if not proxy_index.isValid():
            return
        self.view.selectionModel().setCurrentIndex(
            proxy_index,
            QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows,
        )

    def _set_expanded(self, persistent_index, expanded):
        if self._shutdown or not isValid(self.view):
            return
        proxy_index = QtCore.QModelIndex(persistent_index)
        if proxy_index.isValid():
            self.view.setExpanded(proxy_index, expanded)

    def _begin_rename(self, persistent_index):
        if self._shutdown or not isValid(self.view):
            return
        proxy_index = QtCore.QModelIndex(persistent_index)
        if not proxy_index.isValid():
            return
        self._select(persistent_index)
        shield_manager = getattr(
            self.view, "_motionmaker_extended_row_shields", None
        )
        if shield_manager is not None:
            shield_manager.suspend(proxy_index)
        self.view.edit(proxy_index)

    def _show_generator_menu(self, generator, persistent_index, global_position):
        if self._shutdown or not isValid(self.view):
            return
        proxy_index = QtCore.QModelIndex(persistent_index)
        if not proxy_index.isValid():
            return
        self._select(persistent_index)
        menu = QtWidgets.QMenu(self.view)
        generator_node = dcc_wrapper.node_name_from_nmc_object(generator)
        enabled_action = menu.addAction("Generator enabled")
        enabled_action.setCheckable(True)
        enabled_plug = f"{generator_node}.generatorEnabled"
        enabled_action.setChecked(
            bool(cmds.getAttr(enabled_plug)) if cmds.objExists(enabled_plug) else True
        )
        enabled_action.setEnabled(cmds.objExists(enabled_plug))
        enabled_action.toggled.connect(
            partial(self._set_generator_enabled, enabled_plug)
        )
        menu.addSeparator()
        rename_action = menu.addAction("Rename Generator")
        delete_action = menu.addAction("Delete Generator setup…")
        selected = menu.exec_(global_position)
        if selected is rename_action:
            self.view.edit(proxy_index)
        elif selected is delete_action:
            self.view.delete_generator_setup(generator)

    def _set_generator_enabled(self, plug, enabled):
        try:
            if cmds.objExists(plug):
                cmds.setAttr(plug, enabled)
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended could not change {plug}: {exc}")

    def _column_rects(self, proxy_index):
        rect = self.view.visualRect(proxy_index)
        icon_size = self.view.outliner_delegate.icon_size
        padding = self.view.outliner_delegate.padding
        y = rect.y() + ((rect.height() - icon_size) // 2)
        column_one = QtCore.QRect(
            rect.right() - (2 * icon_size + 2 * padding), y, icon_size, icon_size
        )
        column_two = QtCore.QRect(
            rect.right() - icon_size - padding, y, icon_size, icon_size
        )
        return column_one, column_two

    def _is_disclosure_click(self, proxy_index, position):
        rect = self.view.visualRect(proxy_index)
        return position.x() < rect.x() + self.view.indentation()


class GeneratorRowShield(QtWidgets.QWidget):
    """Transparent child that keeps native mouse events off a Generator row."""

    def __init__(self, manager, persistent_index):
        super().__init__(manager.view.viewport())
        self.manager = manager
        self.persistent_index = persistent_index
        self._pressed_button = QtCore.Qt.NoButton
        self._double_click = False
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setMouseTracking(True)
        self.show()

    def paintEvent(self, event):
        # Intentionally transparent: Autodesk continues to paint the hierarchy.
        event.accept()

    def mouseMoveEvent(self, event):
        QtWidgets.QToolTip.showText(
            event.globalPosition().toPoint(),
            "Double-click to rename; right-click for Generator actions",
            self,
        )
        event.accept()

    def mousePressEvent(self, event):
        self._pressed_button = event.button()
        self._double_click = False
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self._pressed_button = event.button()
        self._double_click = event.button() == QtCore.Qt.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):
        proxy_index = QtCore.QModelIndex(self.persistent_index)
        if proxy_index.isValid():
            position = self.mapTo(self.manager.view.viewport(), event.position().toPoint())
            self.manager.release_generator_row(
                proxy_index,
                event.button(),
                position,
                event.globalPosition().toPoint(),
                self._double_click,
            )
        self._pressed_button = QtCore.Qt.NoButton
        self._double_click = False
        event.accept()

    def contextMenuEvent(self, event):
        # The right-button release already opens the Extended menu.
        event.accept()


class GeneratorRowShieldManager(QtCore.QObject):
    """Maintain transparent input shields over every visible Generator row.

    A viewport event filter alone is too late for a physical macOS mouse click:
    Maya's native QAbstractItemView path can still crash before the deferred
    selection completes. Child widgets receive the window-system event first,
    while leaving Autodesk's painting and models untouched.
    """

    def __init__(self, view, adapter):
        super().__init__(view)
        self.view = view
        self.adapter = adapter
        self.shields = []
        self.suspended_index = None
        self._shutdown = False
        view.viewport().installEventFilter(self)
        view.verticalScrollBar().valueChanged.connect(self.schedule_geometry)
        view.horizontalScrollBar().valueChanged.connect(self.schedule_geometry)
        view.expanded.connect(self.schedule_geometry)
        view.collapsed.connect(self.schedule_geometry)
        view.outliner_delegate.closeEditor.connect(self.resume)
        self.rebuild()

    def eventFilter(self, watched, event):
        if self._shutdown or not isValid(self.view):
            return False
        if watched is self.view.viewport() and event.type() in (
            QtCore.QEvent.Resize,
            QtCore.QEvent.Show,
            QtCore.QEvent.LayoutRequest,
        ):
            self.schedule_geometry()
        return False

    @QtCore.Slot()
    def schedule_geometry(self, *args):
        if self._shutdown:
            return
        QtCore.QTimer.singleShot(0, self.sync_geometry)

    def rebuild(self):
        if self._shutdown or not isValid(self.view):
            return
        for shield in self.shields:
            shield.hide()
            shield.deleteLater()
        self.shields = []

        for character in self.view.get_characters():
            for generator in character.generators:
                model_item = self.view.source_model.get_item_from_nmc_item(nmc_item=generator)
                if model_item is None:
                    continue
                source_index = self.view.source_model.indexFromItem(model_item)
                proxy_index = self.view.proxy_model.mapFromSource(source_index)
                if not proxy_index.isValid():
                    continue
                shield = GeneratorRowShield(
                    self, QtCore.QPersistentModelIndex(proxy_index)
                )
                self.shields.append(shield)
        self.sync_geometry()

    @QtCore.Slot()
    def sync_geometry(self):
        if self._shutdown or not isValid(self.view):
            return
        for shield in self.shields:
            proxy_index = QtCore.QModelIndex(shield.persistent_index)
            if not proxy_index.isValid():
                shield.hide()
                continue
            if (
                self.suspended_index is not None
                and proxy_index == QtCore.QModelIndex(self.suspended_index)
            ):
                shield.hide()
                continue
            rect = self.view.visualRect(proxy_index)
            if rect.isValid() and self.view.viewport().rect().intersects(rect):
                shield.setGeometry(rect)
                shield.show()
                shield.raise_()
            else:
                shield.hide()

    def suspend(self, proxy_index):
        self.suspended_index = QtCore.QPersistentModelIndex(proxy_index)
        self.sync_geometry()

    @QtCore.Slot()
    def resume(self, *args):
        self.suspended_index = None
        self.schedule_geometry()

    def release_generator_row(
        self, proxy_index, button, position, global_position, double_click
    ):
        if self._shutdown or not isValid(self.view):
            return
        source_index = self.view.proxy_model.mapToSource(proxy_index)
        model_item = self.view.source_model.itemFromIndex(source_index)
        if not model_item or model_item.nmc_item.item_type != settings.GENERATOR:
            return
        generator = model_item.nmc_item
        persistent = QtCore.QPersistentModelIndex(proxy_index)
        _column_one, column_two = self.adapter._column_rects(proxy_index)

        if button == QtCore.Qt.RightButton:
            QtCore.QTimer.singleShot(
                SAFE_MOUSE_DEFER_MS,
                partial(
                    self.adapter._show_generator_menu,
                    generator,
                    persistent,
                    global_position,
                ),
            )
        elif button == QtCore.Qt.LeftButton and double_click:
            QtCore.QTimer.singleShot(
                SAFE_MOUSE_DEFER_MS,
                partial(self.adapter._begin_rename, persistent),
            )
        elif button == QtCore.Qt.LeftButton and column_two.contains(position):
            QtCore.QTimer.singleShot(
                SAFE_MOUSE_DEFER_MS,
                partial(
                    self.view.outliner_delegate._show_action_style_menu,
                    generator,
                    position,
                ),
            )
        elif button == QtCore.Qt.LeftButton and self.adapter._is_disclosure_click(
            proxy_index, position
        ):
            expanded = self.view.isExpanded(proxy_index)
            QtCore.QTimer.singleShot(
                SAFE_MOUSE_DEFER_MS,
                partial(self.adapter._set_expanded, persistent, not expanded),
            )
        elif button == QtCore.Qt.LeftButton:
            QtCore.QTimer.singleShot(
                SAFE_MOUSE_DEFER_MS, partial(self.adapter._select, persistent)
            )

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        if isValid(self.view):
            viewport = self.view.viewport()
            if isValid(viewport):
                viewport.removeEventFilter(self)
                viewport.removeEventFilter(self.adapter)
        self.adapter._shutdown = True
        self.adapter._pending_action = None
        self.suspended_index = None
        for shield in self.shields:
            if isValid(shield):
                shield.hide()
                shield.deleteLater()
        self.shields = []

def _create_generator(character, character_node: str, generator_node: str):
    generator = nmc.Generator(
        name=generator_node.split("|")[-1],
        character=character,
        scene_node=dcc_wrapper.get_node_mobject(generator_node),
    )

    path_node = generator_interface.NodeInterface(generator_node).getPathControl()
    if path_node and cmds.nodeType(path_node) == dcc_wrapper.MAYA_PATH_LOCATOR_NODE_TYPE:
        parents = cmds.listRelatives(path_node, parent=True, path=True) or []
        path_node = parents[0] if parents else path_node

    generator.path_locator = nmc.PathLocator(
        name=path_node.split("|")[-1] if path_node else "",
        scene_node=dcc_wrapper.get_node_mobject(path_node) if path_node else None,
        character=character,
        generator=generator,
    )
    dcc_wrapper.load_action_styles_from_nodes(
        character_scene_node=character_node, generator_object=generator
    )
    return generator


def _get_generator(self):
    generators = selected_context_generators(self)
    if len(generators) == 1:
        return generators[0]
    if len(generators) > 1:
        return None

    selected_character = self.get_selected_character()
    if selected_character and selected_character.nmc_item.generators:
        return selected_character.nmc_item.generators[0]

    fallback = selected_or_fallback_generators(self)
    return fallback[0] if len(fallback) == 1 else None


def _get_generator_node(self):
    generator = self.get_generator()
    return dcc_wrapper.node_name_from_nmc_object(generator) if generator else None


def _get_all_generator_nodes_try_selection(self):
    return [
        dcc_wrapper.node_name_from_nmc_object(generator)
        for generator in selected_or_fallback_generators(self)
    ]


def _generator_for_character_action(self, character):
    for generator in selected_context_generators(self):
        if generator.character is character:
            return generator
    return character.generators[0] if character.generators else None


def _add_generator_setup(self, character):
    character_node = dcc_wrapper.node_name_from_nmc_object(character)
    try:
        trail_visible = bool(
            getattr(self, "_motionmaker_extended_motion_trail_visible", True)
        )
        generator_node, _path_node = generator_management.create_generator_setup(
            character_node,
            create_motion_trail=trail_visible,
        )
        self.ui_layer._refresh_multigenerator_model()
        _select_scene_node(self, generator_node)
    except Exception as exc:
        cmds.warning(f"MotionMaker Extended could not add Generator setup: {exc}")
        QtWidgets.QMessageBox.warning(
            self,
            "Add Generator",
            f"Could not create the Generator setup.\n\n{exc}",
        )


def _assign_path_locator_setup(self, generator, path):
    _perform_path_change(
        self,
        generator,
        partial(path_management.assign_path_locator, path=path),
        "Assign Path Locator",
    )


def _create_and_assign_path_locator_setup(self, generator):
    _perform_path_change(
        self,
        generator,
        path_management.create_and_assign_path_locator,
        "Create and Assign Path Locator",
    )


def _perform_path_change(view, generator, operation, title):
    generator_node = dcc_wrapper.node_name_from_nmc_object(generator)
    trail_visible = bool(
        getattr(view, "_motionmaker_extended_motion_trail_visible", True)
    )
    motion_editor = view.motion_editor
    previous_mute = motion_editor.mute_callbacks
    motion_editor.mute_callbacks = True
    try:
        result = operation(
            generator_node,
            create_motion_trail=trail_visible,
        )
    except Exception as exc:
        cmds.warning(f"MotionMaker Extended {title} failed: {exc}")
        QtWidgets.QMessageBox.warning(view, title, str(exc))
        return
    finally:
        motion_editor.mute_callbacks = previous_mute

    # Rebuilding model items and callbacks from inside Autodesk's delegate mouse
    # event is unsafe. Defer the instance-local reload until the release/menu
    # event has fully returned.
    QtCore.QTimer.singleShot(
        SAFE_MOUSE_DEFER_MS,
        partial(_finish_path_change, view, result),
    )


def _finish_path_change(view, result):
    if not isValid(view):
        return
    try:
        _reload_displayed_characters(view, fallback_generator=result.generator)
        clip_widget = getattr(view, "_motionmaker_extended_clip_widget", None)
        if clip_widget is not None and isValid(clip_widget):
            clip_widget.refresh()
            clip_widget.activate_authoring_path(result.path, result.generator)
        else:
            _select_scene_node(view, result.path)
    except Exception as exc:
        cmds.warning(f"MotionMaker Extended Path refresh failed: {exc}")


def _reload_displayed_characters(
    view,
    fallback_generator="",
    explicit_character="",
):
    pinned = {}
    character_nodes = []
    for character in view.get_characters():
        node = _long_name(dcc_wrapper.node_name_from_nmc_object(character))
        if node and cmds.objExists(node):
            character_nodes.append(node)
            pinned[node] = bool(getattr(character, "pinned", False))

    if explicit_character and cmds.objExists(explicit_character):
        explicit_character = _long_name(explicit_character)
        if cmds.nodeType(explicit_character) == "momaCharacter":
            character_nodes = [explicit_character]

    if not character_nodes and fallback_generator and cmds.objExists(fallback_generator):
        parents = cmds.listRelatives(
            fallback_generator,
            parent=True,
            fullPath=True,
            type="momaCharacter",
        ) or []
        character_nodes.extend(parents)

    fresh_characters = []
    for node in _unique_objects(character_nodes):
        character = dcc_wrapper.create_character_object_from_scene_node(node)
        if character is None:
            continue
        extend_character(character)
        character.pinned = pinned.get(node, False)
        fresh_characters.append(character)

    view.clear(force=True)
    for character in fresh_characters:
        view.add_character(character=character)
    _refresh_proxy_and_expansion(view)
    view.ui_layer.enforce_min_outliner_width()


def ensure_character_loaded(view, character_node: str) -> bool:
    """Ensure one owning Character has a fresh, complete instance-local tree."""

    character_node = _long_name(character_node)
    if not character_node or not cmds.objExists(character_node):
        return False
    if cmds.nodeType(character_node) != "momaCharacter":
        return False
    target_uuid = (cmds.ls(character_node, uuid=True) or [""])[0]
    for character in view.get_characters():
        loaded_node = dcc_wrapper.node_name_from_nmc_object(character)
        if not loaded_node or not cmds.objExists(loaded_node):
            continue
        if (cmds.ls(loaded_node, uuid=True) or [None])[0] == target_uuid:
            changed = extend_character(character)
            if changed:
                view.load_characters(list(view.get_characters()))
            _refresh_proxy_and_expansion(view)
            return True

    _reload_displayed_characters(view, explicit_character=character_node)
    return any(
        (cmds.ls(dcc_wrapper.node_name_from_nmc_object(character), uuid=True) or [None])[0]
        == target_uuid
        for character in view.get_characters()
    )


def is_character_loaded(view, character_node: str) -> bool:
    """Read-only UUID test used to avoid proxy invalidation on key selection."""

    character_node = _long_name(character_node)
    if not character_node or not cmds.objExists(character_node):
        return False
    target_uuid = (cmds.ls(character_node, uuid=True) or [""])[0]
    return any(
        (cmds.ls(dcc_wrapper.node_name_from_nmc_object(character), uuid=True) or [None])[0]
        == target_uuid
        for character in view.get_characters()
        if dcc_wrapper.node_name_from_nmc_object(character)
        and cmds.objExists(dcc_wrapper.node_name_from_nmc_object(character))
    )


def owning_character_from_scene_node(node: str) -> str:
    """Resolve a selected MotionMaker-related scene node to its Character."""

    matches = cmds.ls(node, long=True) or []
    if not matches:
        return ""
    node = matches[0]
    node_type = cmds.nodeType(node)
    if node_type == "momaCharacter":
        return node
    if node_type == "momaGenerator":
        try:
            return clip_service.character_for_generator(node)
        except Exception:
            return ""

    # A Path shape resolves through its transform; Character skeleton DAG nodes
    # can resolve by walking ancestors.
    if node_type == "momaPathLocator":
        parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
        if parents:
            node = parents[0]
    current = node
    while current:
        current_type = cmds.nodeType(current)
        if current_type == "momaCharacter":
            return _long_name(current)
        if current_type == "momaGenerator":
            try:
                return clip_service.character_for_generator(current)
            except Exception:
                return ""
        parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
        current = parents[0] if parents else ""

    target_uuid = (cmds.ls(node, uuid=True) or [""])[0]
    if not target_uuid:
        return ""
    owning_characters = {}
    for generator in clip_service.generator_nodes():
        path = clip_service.path_for_generator(generator)
        candidates = [path] if path else []
        candidates.extend(action for _index, action in clip_service.action_style_nodes(generator))
        for candidate in candidates:
            if not candidate or not cmds.objExists(candidate):
                continue
            if (cmds.ls(candidate, uuid=True) or [None])[0] != target_uuid:
                continue
            try:
                character = clip_service.character_for_generator(generator)
                owning_characters[
                    (cmds.ls(character, uuid=True) or [character])[0]
                ] = character
            except Exception:
                continue
    # A shared Path/Action across multiple Characters is not "clearly"
    # traceable; preserve the current hierarchy instead of choosing arbitrarily.
    return next(iter(owning_characters.values())) if len(owning_characters) == 1 else ""


def _delete_generator_setup(self, generator):
    generator_node = dcc_wrapper.node_name_from_nmc_object(generator)
    clip_manager = getattr(self, "_motionmaker_extended_clip_manager", None)
    if clip_manager is None:
        # Compatibility with an already-constructed 0.4 widget during reload.
        clip_manager = getattr(self, "_motionmaker_extended_take_manager", None)
    if clip_manager is not None:
        try:
            clip_manager.assert_generator_not_referenced(generator_node)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Delete Generator",
                f"This Generator cannot be deleted while Clips reference it.\n\n{exc}\n\n"
                "Delete or reassign those Clips first.",
            )
            return
    try:
        plan = generator_management.plan_generator_deletion(generator_node)
    except Exception as exc:
        QtWidgets.QMessageBox.warning(self, "Delete Generator", str(exc))
        return

    remaining = [
        dcc_wrapper.node_name_from_nmc_object(item)
        for item in generator.character.generators
        if item is not generator
    ]
    details = [f"Generator: {plan.generator}"]
    if plan.path:
        details.append(f"Path Locator: {plan.path}")
    if plan.action_controls:
        details.append(f"Action Styles: {len(plan.action_controls)}")
    if plan.visualization:
        details.append(f"Visualization: {plan.visualization}")
    if plan.preserved_nodes:
        kept = ", ".join(item.node for item in plan.preserved_nodes)
        details.append(f"Shared/read-only nodes kept: {kept}")

    answer = QtWidgets.QMessageBox.question(
        self,
        "Delete Generator setup",
        "Delete this MotionMaker Generator setup?\n\n"
        + "\n".join(details)
        + "\n\nThis operation is undoable.",
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
        QtWidgets.QMessageBox.Cancel,
    )
    if answer != QtWidgets.QMessageBox.Yes:
        return

    try:
        generator_management.delete_generator_setup(plan)
        self.ui_layer._refresh_multigenerator_model()
        if remaining:
            _select_scene_node(self, remaining[0])
    except Exception as exc:
        cmds.warning(f"MotionMaker Extended could not delete Generator setup: {exc}")
        QtWidgets.QMessageBox.warning(
            self,
            "Delete Generator",
            f"Could not delete the Generator setup.\n\n{exc}",
        )


def _select_scene_node(view, node: str) -> bool:
    target = _long_name(node)
    for character in view.get_characters():
        candidates = [character]
        for generator in character.generators:
            candidates.extend([generator, generator.path_locator])
            candidates.extend(generator.action_styles)
        for item in candidates:
            if item is None:
                continue
            if _long_name(dcc_wrapper.node_name_from_nmc_object(item)) != target:
                continue
            model_item = _model_item_from_nmc_item(view.source_model, item)
            if model_item is None:
                return False
            source_index = view.source_model.indexFromItem(model_item)
            proxy_index = view.proxy_model.mapFromSource(source_index)
            if not proxy_index.isValid():
                return False
            view.selectionModel().setCurrentIndex(
                proxy_index,
                QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows,
            )
            view.scrollTo(proxy_index)
            # Qt emits OutlinerView.selectionChanged only when the QModelIndex
            # actually changes.  Root Motion authoring can leave the Path row
            # highlighted while Maya selection has moved to the export root;
            # selecting the same row again then emits nothing.  Reuse Autodesk's
            # own typed DCC selection route so hierarchy and scene selection are
            # guaranteed to converge without synthetic UI input.
            scene_uuid = (cmds.ls(target, uuid=True) or [""])[0]
            selected_uuids = {
                value
                for selected in (cmds.ls(selection=True, long=True) or [])
                for value in (cmds.ls(selected, uuid=True) or [])
            }
            if scene_uuid and scene_uuid not in selected_uuids:
                item_type = item.item_type
                if item_type == settings.CHARACTER:
                    dcc_wrapper.select_character_scene_node(item)
                elif item_type == settings.GENERATOR:
                    dcc_wrapper.select_generator_scene_node(item)
                elif item_type == settings.PATH_LOCATOR:
                    dcc_wrapper.select_path_locator(item)
                elif item_type == settings.ACTION_STYLE:
                    dcc_wrapper.select_action_style_scene_node(item)
            return True
    return False


def _model_item_from_nmc_item(source_model, nmc_item):
    """Find an Autodesk outliner item, including children omitted from model_items.

    Autodesk's ``get_item_from_nmc_item`` searches a flat cache.  In Maya 2027
    Path Locator rows can exist in the real tree without being present in that
    cache, so use the stock lookup first and traverse the instance-local model
    only when necessary.
    """

    model_item = source_model.get_item_from_nmc_item(nmc_item=nmc_item)
    if model_item is not None:
        return model_item

    target_uuid = getattr(nmc_item, "uuid", None)
    match = [None]

    def _visit(index):
        candidate_item = source_model.itemFromIndex(index)
        candidate = getattr(candidate_item, "nmc_item", None)
        if candidate is nmc_item or (
            candidate is not None
            and target_uuid is not None
            and getattr(candidate, "uuid", None) == target_uuid
        ):
            match[0] = candidate_item
            return False
        return True

    source_model.walkEntireTreeModel(_visit)
    return match[0]


def select_scene_node(view, node: str) -> bool:
    """Public stable-selection helper used by the Clip Manager."""

    return _select_scene_node(view, node)


def is_scene_node_selected(view, node: str) -> bool:
    """Return whether the local hierarchy already represents ``node``."""

    matches = cmds.ls(node, uuid=True) or [] if node else []
    if not matches:
        return False
    target_uuid = matches[0]
    for item in _selected_nmc_items(view):
        scene_node = dcc_wrapper.node_name_from_nmc_object(item)
        uuids = cmds.ls(scene_node, uuid=True) or [] if scene_node else []
        if uuids and uuids[0] == target_uuid:
            return True
    return False


def _selected_nmc_items(view) -> list:
    result = []
    for proxy_index in view.selectedIndexes():
        if proxy_index.column() != 0:
            continue
        source_index = view.proxy_model.mapToSource(proxy_index)
        model_item = view.source_model.itemFromIndex(source_index)
        if model_item and model_item.nmc_item:
            result.append(model_item.nmc_item)
    return result


def _unique_objects(values) -> list:
    result = []
    seen = set()
    for value in values:
        key = getattr(value, "uuid", id(value))
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _long_name(node: str) -> str:
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else node


def _refresh_proxy_and_expansion(view) -> None:
    """Repair proxy caches after Autodesk adds tree children without row signals."""

    view.proxy_model.invalidate()
    for character in view.get_characters():
        character_item = view.source_model.get_item_from_nmc_item(nmc_item=character)
        character_source = view.source_model.indexFromItem(character_item)
        character_proxy = view.proxy_model.mapFromSource(character_source)
        view.expand(character_proxy)
        for generator in character.generators:
            generator_item = view.source_model.get_item_from_nmc_item(nmc_item=generator)
            if generator_item is None:
                continue
            generator_source = view.source_model.indexFromItem(generator_item)
            generator_proxy = view.proxy_model.mapFromSource(generator_source)
            if generator_proxy.isValid():
                view.expand(generator_proxy)
    if view.motion_editor:
        view.motion_editor.invalidate_cache()
        view.motion_editor.update_view()
    shield_manager = getattr(view, "_motionmaker_extended_row_shields", None)
    if shield_manager is not None:
        shield_manager.rebuild()
