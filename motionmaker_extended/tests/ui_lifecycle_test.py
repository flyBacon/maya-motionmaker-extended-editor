"""Disposable headless Qt lifecycle/selection probe for the Extended Editor."""

import os
import sys

from PySide6 import QtCore, QtWidgets


# Maya standalone otherwise creates only a QCoreApplication, so create the GUI
# application before initializing Maya for this isolated widget test.
app = QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from maya.app.general.mayaMixin import MayaQWidgetDockableMixin
from motionmaker_extended.editor import (
    WINDOW_TITLE,
    MotionMakerExtendedWindow,
    _EmbeddedMOMAWindow,
)
from motionmaker_extended import (
    clip_manager,
    generator_management,
    motion_trails,
    multigenerator,
    pose_keys,
    root_guide,
    root_motion,
    ui_style,
    viewport_focus,
)
from motionmaker_extended.clip_ui import ClipManagerWidget
from maya.plugin.motionMaker.nmc import dcc_wrapper


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
assert WINDOW_TITLE == "MotionMaker Extended Editor"
assert issubclass(MotionMakerExtendedWindow, MayaQWidgetDockableMixin)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_ui_test", characterVersion=1
)[0]
for _index in range(2):
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    cmds.motionMaker(generator, addPathLocator=True)
    cmds.motionMaker(generator, addActionStyle="basic_wolf")

for _cycle in range(3):
    cmds.select(character, replace=True)
    window = _EmbeddedMOMAWindow(parent=None)
    window.resize(1100, 700)
    app.processEvents()

    view = window.outliner_view
    character_object = view.get_characters()[0]
    assert len(character_object.generators) == 2
    clip_widget = ClipManagerWidget(window)
    assert len(clip_widget._scene_callbacks) >= 6
    assert clip_widget._pose_status_timer.isActive()
    assert clip_widget._pose_status_timer.interval() == 750
    assert [
        clip_widget.table.horizontalHeaderItem(column).text()
        for column in range(clip_widget.table.columnCount())
    ] == [
        "",
        "Name",
        "Pre",
        "Start",
        "End",
        "Post",
        "Duration",
        "Generator",
        "Action Style",
        "Prep",
        "Sync",
    ]
    assert clip_widget.create_trail_checkbox.isChecked()
    assert clip_widget.create_trail_checkbox.text() == "Extended Motion Trail"
    assert view._motionmaker_extended_motion_trail_visible is True
    assert clip_widget.table.editTriggers() == QtWidgets.QAbstractItemView.DoubleClicked
    for removed_control in (
        "frame_button",
        "sync_selected_button",
        "sync_all_button",
        "refresh_button",
    ):
        assert not hasattr(clip_widget, removed_control)
    assert clip_widget.sync_button.text() == "Sync Selected"
    assert clip_widget.extract_root_button.text() == "Extract Root Motion"
    assert clip_widget.bake_root_button.text() == "Bake Root Motion"
    assert not hasattr(clip_widget, "prepare_reference_button")
    assert clip_widget.rebase_start_checkbox.text() == "Rebase Root at Clip Start"
    assert not clip_widget.rebase_start_checkbox.isChecked()
    assert clip_widget.maintenance_button.text() == "Maintenance"
    assert clip_widget.rebuild_reference_action.text() == "Rebuild Reference Mesh"
    assert clip_widget.open_game_exporter_button.text() == "Open Game Exporter"
    assert clip_widget.mode_label.text() == "MODE"
    assert clip_widget.animation_mode_button.text() == "ANIMATION"
    assert clip_widget.root_motion_mode_button.text() == "ROOT MOTION"
    assert clip_widget.animation_mode_button.isChecked()
    assert not clip_widget.root_motion_mode_button.isChecked()
    assert clip_widget.mode_group.exclusive()
    assert clip_widget.clips_label.text() == "CLIPS"
    assert clip_widget.generate_label.text() == "GENERATE"
    assert clip_widget.root_motion_label.text() == "ROOT MOTION"
    assert clip_widget.export_label.text() == "EXPORT"
    assert clip_widget.clips_label.width() == clip_widget.export_label.width()
    assert clip_widget.generate_label.width() == clip_widget.export_label.width()
    assert clip_widget.clips_label.alignment() & QtCore.Qt.AlignRight
    assert clip_widget.generate_label.alignment() & QtCore.Qt.AlignRight
    assert clip_widget.export_label.alignment() & QtCore.Qt.AlignRight
    assert clip_widget.pose_keys_label.text() == "CLIPBOARD"
    assert clip_widget.pose_keys_label.width() == clip_widget.clips_label.width()
    assert clip_widget.mode_label.width() == clip_widget.clips_label.width()
    assert clip_widget.root_motion_label.width() == clip_widget.clips_label.width()
    assert clip_widget.mode_label.alignment() & QtCore.Qt.AlignRight
    assert clip_widget.root_motion_label.alignment() & QtCore.Qt.AlignRight
    assert clip_widget.clipboard_status_label.text() == "—"
    assert clip_widget.copy_selection_button.text() == "Copy Selection"
    assert clip_widget.copy_poses_button.text() == "Copy Poses"
    assert clip_widget.smart_paste_button.text() == "Paste Pose"
    assert clip_widget.paste_initial_pose_button.text() == "Paste Init. Pose"
    assert clip_widget.delete_clip_keys_button.text() == "Clear Clip Keys"
    assert clip_widget.generate_button.text() == "(Re)Generate Clip"
    assert clip_widget.duplicate_button.text() == "Duplicate Clip"
    assert clip_widget.mirror_path_button.text() == "Mirror Path"
    assert not clip_widget.mirror_path_button.isEnabled()
    assert clip_widget.mirror_axis_combo.currentText() == "Z"
    assert [
        clip_widget.mirror_axis_combo.itemText(index)
        for index in range(clip_widget.mirror_axis_combo.count())
    ] == ["Z", "X"]
    assert not clip_widget.mirror_axis_combo.isEnabled()
    assert clip_widget.delete_button.text() == "Delete Clip"
    assert clip_widget.generate_selection_button.text() == "(Re)Generate Selection"
    assert not clip_widget.generate_selection_button.isEnabled()
    semantic_roles = {
        clip_widget.add_button: "clip_primary",
        clip_widget.duplicate_button: "clip_secondary",
        clip_widget.mirror_path_button: "clip_secondary",
        clip_widget.delete_button: "destructive",
        clip_widget.generate_button: "generate_primary",
        clip_widget.generate_selection_button: "generate_secondary",
        clip_widget.delete_clip_keys_button: "destructive",
        clip_widget.copy_selection_button: "copy_secondary",
        clip_widget.copy_poses_button: "copy_primary",
        clip_widget.smart_paste_button: "paste_primary",
        clip_widget.paste_initial_pose_button: "paste_secondary",
        clip_widget.extract_root_button: "root_primary",
        clip_widget.bake_root_button: "root_primary",
    }
    for button, role in semantic_roles.items():
        assert button.property("mmeSemanticRole") == role
        assert button.styleSheet() == ui_style.button_style(role)
        assert "QPushButton:disabled" in button.styleSheet()
    for neutral in (
        clip_widget.timeline_button,
        clip_widget.animation_mode_button,
        clip_widget.root_motion_mode_button,
        clip_widget.maintenance_button,
        clip_widget.simplify_root_button,
        clip_widget.sync_button,
        clip_widget.open_game_exporter_button,
    ):
        assert not neutral.styleSheet()
        assert neutral.property("mmeSemanticRole") is None

    def brightness(role):
        color = ui_style.BUTTON_ROLES[role][0].lstrip("#")
        red, green, blue = (
            int(color[index:index + 2], 16) for index in (0, 2, 4)
        )
        return (red + green + blue) / 3.0
    assert brightness("clip_primary") > brightness("clip_secondary")
    assert brightness("copy_primary") > brightness("copy_secondary")
    assert brightness("paste_primary") > brightness("paste_secondary")
    root_rgb = tuple(
        int(ui_style.BUTTON_ROLES["root_primary"][0][index:index + 2], 16)
        for index in (1, 3, 5)
    )
    copy_rgb = tuple(
        int(ui_style.BUTTON_ROLES["copy_primary"][0][index:index + 2], 16)
        for index in (1, 3, 5)
    )
    paste_rgb = tuple(
        int(ui_style.BUTTON_ROLES["paste_primary"][0][index:index + 2], 16)
        for index in (1, 3, 5)
    )
    assert root_rgb[2] > root_rgb[1] > root_rgb[0]
    assert copy_rgb[0] > copy_rgb[1] > copy_rgb[2]
    assert paste_rgb[1] > paste_rgb[2] > paste_rgb[0]
    assert clip_widget.clips_label.width() >= clip_widget.root_motion_label.fontMetrics().horizontalAdvance("ROOT MOTION")
    assert clip_widget.simplify_root_button.text() == "Simplify Range"
    assert not clip_widget.simplify_root_button.isEnabled()
    assert clip_widget.minimumWidth() >= max(
        row.minimumSize().width() for row in clip_widget._action_row_layouts
    )
    clips_row = clip_widget._action_row_layouts[1]
    assert [
        clips_row.indexOf(widget)
        for widget in (
            clip_widget.clips_label,
            clip_widget.add_button,
            clip_widget.duration_spin,
            clip_widget.duplicate_button,
            clip_widget.mirror_path_button,
            clip_widget.mirror_axis_combo,
            clip_widget.delete_button,
        )
    ] == sorted(
        clips_row.indexOf(widget)
        for widget in (
            clip_widget.clips_label,
            clip_widget.add_button,
            clip_widget.duration_spin,
            clip_widget.duplicate_button,
            clip_widget.mirror_path_button,
            clip_widget.mirror_axis_combo,
            clip_widget.delete_button,
        )
    )
    delete_spacer = clips_row.itemAt(
        clips_row.indexOf(clip_widget.delete_button) - 1
    ).spacerItem()
    assert delete_spacer is not None
    assert delete_spacer.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Expanding
    generate_row = clip_widget._action_row_layouts[2]
    assert [
        generate_row.indexOf(widget)
        for widget in (
            clip_widget.generate_label,
            clip_widget.generate_button,
            clip_widget.generate_selection_button,
            clip_widget.delete_clip_keys_button,
        )
    ] == sorted(
        generate_row.indexOf(widget)
        for widget in (
            clip_widget.generate_label,
            clip_widget.generate_button,
            clip_widget.generate_selection_button,
            clip_widget.delete_clip_keys_button,
        )
    )
    clear_spacer = generate_row.itemAt(
        generate_row.indexOf(clip_widget.delete_clip_keys_button) - 1
    ).spacerItem()
    assert clear_spacer is not None
    assert clear_spacer.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Expanding
    assert [
        clip_widget.placement_combo.itemText(index)
        for index in range(clip_widget.placement_combo.count())
    ] == ["All on Path", "Relative to Anchor"]
    clip_widget.placement_combo.setCurrentIndex(
        clip_widget.placement_combo.findData(pose_keys.PLACEMENT_ALL_ON_PATH)
    )
    assert not clip_widget.extract_root_button.isEnabled()
    assert not clip_widget.bake_root_button.isEnabled()
    assert clip_widget.table.columnWidth(clip_widget.COL_EXPORT) == 20
    assert clip_widget.table.horizontalHeader().sectionsClickable()

    if _cycle == 0:
        original_resolution = cmds.getAttr(character + ".CharacterResolution")
        original_skeleton = cmds.getAttr(character + ".CharacterSkeleton")
        clip_widget.root_motion_mode_button.click()
        app.processEvents()
        assert clip_widget.root_motion_mode_button.isChecked()
        assert not clip_widget.animation_mode_button.isChecked()
        assert cmds.getAttr(character + ".visibility")
        resolution_labels = cmds.attributeQuery(
            "CharacterResolution", node=character, listEnum=True
        )[0].split(":")
        skeleton_labels = cmds.attributeQuery(
            "CharacterSkeleton", node=character, listEnum=True
        )[0].split(":")
        assert resolution_labels[
            cmds.getAttr(character + ".CharacterResolution")
        ].lower() == "none"
        assert skeleton_labels[
            cmds.getAttr(character + ".CharacterSkeleton")
        ].lower() == "off"
        assert all(
            cmds.getAttr(generator_management.generator_visualization(node) + ".visibility")
            for node in cmds.listRelatives(character, children=True, fullPath=True) or []
            if cmds.nodeType(node) == "momaGenerator"
        )
        clip_widget.animation_mode_button.click()
        app.processEvents()
        assert cmds.getAttr(character + ".CharacterResolution") == original_resolution
        assert cmds.getAttr(character + ".CharacterSkeleton") == original_skeleton
        assert all(
            not cmds.getAttr(generator_management.generator_visualization(node) + ".visibility")
            for node in cmds.listRelatives(character, children=True, fullPath=True) or []
            if cmds.nodeType(node) == "momaGenerator"
        )

    if _cycle == 0:
        # Exercise the Character-row operation itself: native Generator + Path,
        # immediate model repair, and selection of the new Generator.
        view.add_generator_setup(character_object)
        app.processEvents()
        character_object = view.get_characters()[0]
        assert len(character_object.generators) == 3
        added = character_object.generators[-1]
        added_node = dcc_wrapper.node_name_from_nmc_object(added)
        added_path = dcc_wrapper.node_name_from_nmc_object(added.path_locator)
        assert cmds.objExists(added_node)
        assert cmds.objExists(added_path)
        assert generator_management.ensure_generator_visualization(added_node)[1] is False
        added_trails = motion_trails.find_path_motion_trails(added_path)
        assert len(added_trails) == 1
        assert not added.action_styles
        assert view.get_generator() is added

        # The service mutation triggers the same installed Generator/Path callbacks;
        # verify the branch disappears before continuing selection/lifecycle checks.
        generator_management.delete_generator_setup(added_node)
        window._refresh_multigenerator_model()
        app.processEvents()
        character_object = view.get_characters()[0]
        assert len(character_object.generators) == 2
        assert not cmds.objExists(added_node)
        assert not cmds.objExists(added_path)
        assert not cmds.objExists(added_trails[0].node)

        # Toggle off changes visibility only: setup creation still creates and
        # retargets the one owned trail, but keeps its handle hidden.
        clip_widget.create_trail_checkbox.setChecked(False)
        assert view._motionmaker_extended_motion_trail_visible is False
        view.add_generator_setup(character_object)
        app.processEvents()
        character_object = view.get_characters()[0]
        no_trail = character_object.generators[-1]
        no_trail_node = dcc_wrapper.node_name_from_nmc_object(no_trail)
        no_trail_path = dcc_wrapper.node_name_from_nmc_object(no_trail.path_locator)
        hidden_trails = motion_trails.find_path_motion_trails(no_trail_path)
        assert len(hidden_trails) == 1
        assert not cmds.getAttr(hidden_trails[0].handle + ".visibility")
        generator_management.delete_generator_setup(no_trail_node)
        window._refresh_multigenerator_model()
        app.processEvents()
        clip_widget.create_trail_checkbox.setChecked(True)
        character_object = view.get_characters()[0]

        # Exercise the Extended instance-local replacements for Autodesk's
        # Assign Path / Create-and-Assign Path operations. Model/callback rebuild
        # is intentionally deferred beyond the delegate mouse-event boundary.
        primary = character_object.generators[0]
        original_path = dcc_wrapper.node_name_from_nmc_object(primary.path_locator)
        view.create_and_assign_path_locator_setup(primary)
        path_change_loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(
            multigenerator.SAFE_MOUSE_DEFER_MS + 50,
            path_change_loop.quit,
        )
        path_change_loop.exec()
        character_object = view.get_characters()[0]
        primary = character_object.generators[0]
        replacement_path = dcc_wrapper.node_name_from_nmc_object(primary.path_locator)
        assert cmds.ls(replacement_path, long=True)[0] != cmds.ls(original_path, long=True)[0]
        assert len(motion_trails.find_path_motion_trails(replacement_path)) == 1

        view.assign_path_locator_setup(primary, original_path)
        path_assign_loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(
            multigenerator.SAFE_MOUSE_DEFER_MS + 50,
            path_assign_loop.quit,
        )
        path_assign_loop.exec()
        character_object = view.get_characters()[0]
        primary = character_object.generators[0]
        restored_path = dcc_wrapper.node_name_from_nmc_object(primary.path_locator)
        assert cmds.ls(restored_path, long=True)[0] == cmds.ls(original_path, long=True)[0]
        assert len(motion_trails.find_path_motion_trails(restored_path)) == 1

    second = character_object.generators[1]
    second_node = dcc_wrapper.node_name_from_nmc_object(second)
    model_item = view.source_model.get_item_from_nmc_item(nmc_item=second)
    proxy_index = view.proxy_model.mapFromSource(view.source_model.indexFromItem(model_item))
    assert proxy_index.isValid()

    # Verify that the native viewport is covered by an instance-local input
    # shield. Physical mouse interaction is verified in full Maya; standalone
    # validates the same stable QItemSelectionModel route used by that shield.
    # Do not inject a low-level synthetic QMouseEvent: Maya standalone and the
    # macOS window server treat those differently from a physical mouse click.
    shield_manager = view._motionmaker_extended_row_shields
    shield_manager.sync_geometry()
    shield = next(
        item
        for item in shield_manager.shields
        if QtCore.QModelIndex(item.persistent_index) == proxy_index
    )
    assert not shield.isHidden()
    assert shield.rect().isValid()
    # This is the stable route used by
    # create/delete refresh logic and scene-selection synchronization.
    view.selectionModel().setCurrentIndex(
        proxy_index,
        QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows,
    )
    # Maya standalone can defer SelectionChanged beyond Autodesk's synchronous
    # OutlinerView blocker. Keep the disposable programmatic selection guarded
    # while its queued event is drained (no synthetic mouse event is injected).
    window.selection_callback_blocked = True
    window._extended_selection_restore_blocked = True
    app.processEvents()
    window.selection_callback_blocked = False
    window._extended_selection_restore_blocked = False
    direct_selected = view.get_generator()
    assert direct_selected is not None
    assert dcc_wrapper.node_name_from_nmc_object(direct_selected) == second_node
    assert not view.grab().isNull()  # selected Generator controls paint successfully

    # Regression: the Path QModel row can remain current while Prepare changes
    # Maya selection to an export root. Re-selecting that same row must invoke
    # Autodesk's typed scene-selection route even though Qt emits no new delta.
    second_path = dcc_wrapper.node_name_from_nmc_object(second.path_locator)
    assert multigenerator.select_scene_node(view, second_path)
    assert cmds.ls(selection=True, uuid=True) == cmds.ls(second_path, uuid=True)
    dummy_export_root = cmds.createNode("joint", name="MME_SelectionRegressionRoot")
    cmds.select(dummy_export_root, replace=True)
    assert multigenerator.select_scene_node(view, second_path)
    assert cmds.ls(selection=True, uuid=True) == cmds.ls(second_path, uuid=True)
    cmds.delete(dummy_export_root)

    if _cycle == 0:
        # Exercise the actual Add button route, inline editable cells and
        # Generator combo. Action Style follows the newly selected Generator.
        clip_widget.duration_spin.setValue(37)
        clip_widget.add_clip()
        assert clip_widget.table.rowCount() == 1
        assert clip_widget.mirror_path_button.isEnabled()
        assert clip_widget.mirror_axis_combo.isEnabled()
        undo_before_axis = cmds.undoInfo(query=True, undoName=True)
        clip_widget.mirror_axis_combo.setCurrentText("X")
        assert cmds.undoInfo(query=True, undoName=True) == undo_before_axis
        clip_widget.mirror_axis_combo.setCurrentText("Z")
        original_path_lookup = clip_manager.path_for_generator
        clip_manager.path_for_generator = lambda _generator: ""
        clip_widget._update_clip_highlight()
        assert not clip_widget.mirror_path_button.isEnabled()
        assert not clip_widget.mirror_axis_combo.isEnabled()
        clip_manager.path_for_generator = original_path_lookup
        clip_widget._update_clip_highlight()
        assert clip_widget.mirror_path_button.isEnabled()
        assert clip_widget.mirror_axis_combo.isEnabled()
        assert clip_widget.extract_root_button.isEnabled()
        assert not clip_widget.bake_root_button.isEnabled()
        record_id = clip_widget.manager.records[0].record_id
        export_item = clip_widget.table.item(0, clip_widget.COL_EXPORT)
        assert export_item.checkState() == QtCore.Qt.Checked
        assert not (export_item.flags() & QtCore.Qt.ItemIsSelectable)
        assert clip_widget.table.horizontalHeaderItem(
            clip_widget.COL_EXPORT
        ).checkState() == QtCore.Qt.Checked
        clip_widget.table.horizontalHeader().sectionClicked.emit(
            clip_widget.COL_EXPORT
        )
        assert not clip_widget.manager.is_export_selected(record_id)
        assert clip_widget.table.horizontalHeaderItem(
            clip_widget.COL_EXPORT
        ).checkState() == QtCore.Qt.Unchecked
        clip_widget.table.horizontalHeader().sectionClicked.emit(
            clip_widget.COL_EXPORT
        )
        assert clip_widget.manager.is_export_selected(record_id)
        clip_widget.table.item(0, clip_widget.COL_EXPORT).setCheckState(
            QtCore.Qt.Unchecked
        )
        app.processEvents()
        assert not clip_widget.manager.is_export_selected(record_id)
        clip_widget.table.item(0, clip_widget.COL_EXPORT).setCheckState(
            QtCore.Qt.Checked
        )
        app.processEvents()
        assert clip_widget.manager.is_export_selected(record_id)
        assert (
            clip_widget.manager.records[0].end_frame
            - clip_widget.manager.records[0].start_frame
            + 1
        ) == 37.0
        clip_widget.table.item(0, clip_widget.COL_NAME).setText("UI Clip")
        app.processEvents()
        clip_widget.table.item(0, clip_widget.COL_END).setText("420")
        app.processEvents()
        clip_widget.table.item(0, clip_widget.COL_START).setText("401")
        app.processEvents()

        generator_combo = clip_widget.table.cellWidget(0, clip_widget.COL_GENERATOR)
        initial_uuid = clip_widget.manager.records[0].generator_uuid
        first_node = dcc_wrapper.node_name_from_nmc_object(character_object.generators[0])
        first_path = dcc_wrapper.node_name_from_nmc_object(
            character_object.generators[0].path_locator
        )
        trail = motion_trails.create_path_motion_trail(first_path, 1, 10)
        desired_uuid = cmds.ls(first_node, uuid=True)[0]
        desired_index = generator_combo.findData(desired_uuid)
        assert desired_index >= 0
        assert desired_uuid != initial_uuid
        generator_combo.setCurrentIndex(desired_index)
        app.processEvents()
        record = clip_widget.manager.get(record_id)
        assert record.name == "UI Clip"
        assert (record.start_frame, record.end_frame) == (401.0, 420.0)
        assert record.generator_uuid == desired_uuid

        clip_widget.refresh()
        clip_widget.table.selectRow(0)
        clip_widget.focus_selected()
        app.processEvents()
        assert cmds.playbackOptions(query=True, minTime=True) == 377.0
        assert cmds.playbackOptions(query=True, maxTime=True) == 444.0
        assert cmds.currentTime(query=True) == 401.0
        assert clip_widget.table.item(0, clip_widget.COL_PRE).text() == "377"
        assert clip_widget.table.item(0, clip_widget.COL_POST).text() == "444"
        assert clip_widget.table.item(0, clip_widget.COL_DURATION).text() == "20 fr / 0.83 s"
        assert clip_widget.selected_record_id() == record_id
        selected_path = (cmds.ls(selection=True, long=True) or [""])[0]
        expected_path = cmds.ls(first_path, long=True)[0]
        assert selected_path == expected_path, (selected_path, expected_path)
        assert clip_widget._last_hierarchy_selection_succeeded
        other_paths = [
            dcc_wrapper.node_name_from_nmc_object(item.path_locator)
            for item in character_object.generators
            if dcc_wrapper.node_name_from_nmc_object(item.path_locator) != first_path
        ]
        assert cmds.getAttr(expected_path + ".visibility") is True
        assert all(cmds.getAttr(path + ".visibility") is False for path in other_paths)
        hierarchy_selection = []
        for proxy_index in view.selectedIndexes():
            if proxy_index.column() != 0:
                continue
            source_index = view.proxy_model.mapToSource(proxy_index)
            model_item = view.source_model.itemFromIndex(source_index)
            if model_item and model_item.nmc_item:
                hierarchy_selection.extend(
                    cmds.ls(
                        dcc_wrapper.node_name_from_nmc_object(model_item.nmc_item),
                        long=True,
                    )
                    or []
                )
        assert expected_path in hierarchy_selection, hierarchy_selection
        guard_loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(
            multigenerator.SAFE_MOUSE_DEFER_MS + 50,
            guard_loop.quit,
        )
        guard_loop.exec()
        assert not window.selection_callback_blocked
        assert not window._extended_selection_restore_blocked
        assert len(view.get_characters()) == 1
        assert cmds.getAttr(trail.node + ".startTime") == 377.0
        assert cmds.getAttr(trail.node + ".endTime") == 444.0

        # A valid Clip restores a deliberately blank embedded model from its
        # Generator UUID -> Character chain, then selects the current live Path.
        window.selection_callback_blocked = True
        window._extended_selection_restore_blocked = True
        cmds.select(clear=True)
        view.clear(force=True)
        app.processEvents()
        assert not view.get_characters()
        window.selection_callback_blocked = False
        window._extended_selection_restore_blocked = False
        clip_widget.focus_selected()
        app.processEvents()
        assert len(view.get_characters()) == 1
        assert len(view.get_characters()[0].generators) == 2
        assert (cmds.ls(selection=True, long=True) or [""])[0] == expected_path
        assert clip_widget._last_hierarchy_selection_succeeded

        # Direct scene selection of a traceable MotionMaker node follows the
        # same instance-local rebuild route; no synthetic mouse event is used.
        view.clear(force=True)
        cmds.select(expected_path, replace=True)
        window._refresh_multigenerator_model()
        app.processEvents()
        assert len(view.get_characters()) == 1
        assert len(view.get_characters()[0].generators) == 2
        assert multigenerator.select_scene_node(view, expected_path)

        # Graph Editor/key selection must not clear/rebuild this hierarchy or
        # deselect its curve input. The Extended callback deliberately ignores
        # a non-MotionMaker animCurve selection.
        cmds.setKeyframe(expected_path, attribute="translateX", time=1, value=0)
        anim_curve = (cmds.listConnections(
            expected_path + ".translateX", source=True, destination=False,
            type="animCurve",
        ) or [""])[0]
        assert anim_curve
        cmds.select(anim_curve, replace=True)
        app.processEvents()
        app.processEvents()
        assert (cmds.ls(selection=True, uuid=True) or [""])[0] == cmds.ls(
            anim_curve, uuid=True
        )[0]
        assert len(view.get_characters()) == 1
        assert multigenerator.is_scene_node_selected(view, expected_path)

        # The focus controller's editing guard is testable in standalone even
        # though a real modelPanel/keyboard handoff requires full Maya.
        line_edit = QtWidgets.QLineEdit(clip_widget)
        spin_box = QtWidgets.QSpinBox(clip_widget)
        combo = QtWidgets.QComboBox(clip_widget)
        assert viewport_focus._is_editing_widget(line_edit)
        assert viewport_focus._is_editing_widget(spin_box)
        assert viewport_focus._is_editing_widget(combo)
        widths = [
            clip_widget.table.columnWidth(column)
            for column in (
                clip_widget.COL_PRE,
                clip_widget.COL_START,
                clip_widget.COL_END,
                clip_widget.COL_POST,
            )
        ]
        assert len(set(widths)) == 1
        for column in (clip_widget.COL_PRE, clip_widget.COL_POST):
            item = clip_widget.table.item(0, column)
            assert not (item.flags() & QtCore.Qt.ItemIsEditable)
            assert item.foreground().color().name() == "#8a8a8a"
        for column in (clip_widget.COL_START, clip_widget.COL_END):
            assert clip_widget.table.item(0, column).flags() & QtCore.Qt.ItemIsEditable

        # Boundary cells jump current time only. Direct slot calls test controller
        # semantics without synthetic mouse injection.
        cmds.playbackOptions(minTime=700, maxTime=800)
        expected_times = {
            clip_widget.COL_PRE: 377.0,
            clip_widget.COL_START: 401.0,
            clip_widget.COL_END: 420.0,
            clip_widget.COL_POST: 444.0,
        }
        for column, expected_time in expected_times.items():
            clip_widget._time_cell_clicked(0, column)
            assert cmds.currentTime(query=True) == expected_time
            assert cmds.playbackOptions(query=True, minTime=True) == 700.0
            assert cmds.playbackOptions(query=True, maxTime=True) == 800.0

        # Direct controller calls (no synthetic mouse) prove the common
        # mode-aware routing used by Clip rows and all time cells.
        resolved = clip_widget.manager.resolve(record)
        visualization = generator_management.generator_visualization(
            resolved.generator
        )
        guide = root_guide.create_or_update(
            record,
            resolved,
            visualization,
            tuple(
                root_guide.GuideSample(
                    float(frame), (float(frame), 0.0, 0.0), 0.0
                )
                for frame in range(401, 421)
            ),
            {"root_policy": "ground", "source_revision": 0},
        ).node
        routed_columns = (
            clip_widget.COL_NAME,
            clip_widget.COL_PRE,
            clip_widget.COL_START,
            clip_widget.COL_END,
            clip_widget.COL_POST,
        )
        for column in routed_columns:
            clip_widget._cell_clicked(0, column)
            assert cmds.ls(selection=True, uuid=True) == cmds.ls(
                expected_path, uuid=True
            )
        clip_widget.root_motion_mode_button.click()
        app.processEvents()
        for column in routed_columns:
            clip_widget._cell_clicked(0, column)
            assert cmds.ls(selection=True, uuid=True) == cmds.ls(guide, uuid=True)
        root_trail = motion_trails.find_root_motion_trails(guide)[0]
        assert cmds.getAttr(root_trail.node + ".startTime") == 401.0
        assert cmds.getAttr(root_trail.node + ".endTime") == 420.0
        clip_widget.animation_mode_button.click()
        app.processEvents()

        # Pose/Keys labels update from Maya's time-change callback without a
        # manual Refresh.  Every smart decision is visible before click.
        pose_keys.reset_runtime_clipboard_metadata()
        cmds.currentTime(390)
        app.processEvents()
        app.processEvents()
        assert clip_widget.copy_poses_button.text() == "Copy Poses 377–390"
        assert clip_widget.copy_poses_button.isEnabled()
        assert not clip_widget.smart_paste_button.isEnabled()

        cmds.currentTime(401)
        app.processEvents()
        clip_widget.copy_selection()
        assert clip_widget.clipboard_status_label.text() == "1 pose"
        assert clip_widget.smart_paste_button.text() == "Paste Pose"
        assert clip_widget.smart_paste_button.isEnabled()

        cmds.currentTime(420)
        app.processEvents()
        clip_widget.copy_poses()
        assert clip_widget.clipboard_status_label.text() == "20 poses"
        cmds.currentTime(401)
        app.processEvents()
        app.processEvents()
        assert clip_widget.smart_paste_button.text() == "Paste 20 Poses"
        assert clip_widget.smart_paste_button.isEnabled()
        cmds.currentTime(440)
        app.processEvents()
        app.processEvents()
        assert clip_widget.smart_paste_button.text() == "Paste 20 Poses"
        assert clip_widget.smart_paste_button.isEnabled()
        cmds.currentTime(445)
        app.processEvents()
        app.processEvents()
        assert not clip_widget.copy_poses_button.isEnabled()
        assert not clip_widget.smart_paste_button.isEnabled()
        assert not clip_widget.paste_initial_pose_button.isEnabled()
        assert clip_widget.copy_selection_button.isEnabled()
        relative_index = clip_widget.placement_combo.findData(
            pose_keys.PLACEMENT_RELATIVE_TO_ANCHOR
        )
        clip_widget.placement_combo.setCurrentIndex(relative_index)
        assert QtCore.QSettings("MotionMakerExtended", "ClipManager").value(
            "poseKeysPlacement"
        ) == pose_keys.PLACEMENT_RELATIVE_TO_ANCHOR
        clip_widget.placement_combo.setCurrentIndex(
            clip_widget.placement_combo.findData(pose_keys.PLACEMENT_ALL_ON_PATH)
        )
        cmds.currentTime(401)
        app.processEvents()
        app.processEvents()

        # Optional Maya timeUnitChanged callback re-derives UI-only context;
        # Start/End metadata remains unchanged.
        cmds.currentUnit(time="ntsc")
        app.processEvents()
        app.processEvents()
        assert clip_widget.table.item(0, clip_widget.COL_PRE).text() == "371"
        assert clip_widget.table.item(0, clip_widget.COL_POST).text() == "450"
        assert clip_widget.table.item(0, clip_widget.COL_DURATION).text() == "20 fr / 0.67 s"
        assert (record.start_frame, record.end_frame) == (401.0, 420.0)
        cmds.currentUnit(time="film")
        app.processEvents()
        app.processEvents()

        # The button controller must not implicitly call focus_clip().
        cmds.snapshot(trail.node, edit=True, startTime=600, endTime=650)
        cmds.playbackOptions(minTime=700, maxTime=800)
        cmds.currentTime(750)
        generated = []
        stale_marked = []
        original_generate = clip_widget.manager.generate
        original_mark_stale = root_motion.mark_clip_stale
        clip_widget.manager.generate = lambda value: generated.append(value.record_id)
        root_motion.mark_clip_stale = (
            lambda manager, value: stale_marked.append(value.record_id) or True
        )
        clip_widget.generate_selected()
        clip_widget.manager.generate = original_generate
        root_motion.mark_clip_stale = original_mark_stale
        assert generated == [record_id]
        assert stale_marked == [record_id]
        assert cmds.playbackOptions(query=True, minTime=True) == 700.0
        assert cmds.playbackOptions(query=True, maxTime=True) == 800.0
        assert cmds.currentTime(query=True) == 750.0
        assert cmds.getAttr(trail.node + ".startTime") == 600.0
        assert cmds.getAttr(trail.node + ".endTime") == 650.0

        # A Time Slider Shift-selection is passed through exactly.
        cmds.playbackOptions(
            selectionVisible=True,
            selectionStartTime=405,
            selectionEndTime=410,
        )
        clip_widget._refresh_pose_keys_ui()
        assert clip_widget.generate_selection_button.isEnabled()
        assert "405–410" in clip_widget.generate_selection_button.toolTip()
        generated_ranges = []
        selection_stale = []
        original_generate_selection = clip_widget.manager.generate_selection
        original_mark_stale = root_motion.mark_clip_stale
        clip_widget.manager.generate_selection = (
            lambda value, start, end: generated_ranges.append(
                (value.record_id, start, end)
            )
        )
        root_motion.mark_clip_stale = (
            lambda manager, value: selection_stale.append(value.record_id) or True
        )
        clip_widget.generate_selection()
        clip_widget.manager.generate_selection = original_generate_selection
        root_motion.mark_clip_stale = original_mark_stale
        assert generated_ranges == [(record_id, 405.0, 410.0)]
        assert selection_stale == [record_id]
        assert cmds.playbackOptions(query=True, minTime=True) == 700.0
        assert cmds.playbackOptions(query=True, maxTime=True) == 800.0
        assert cmds.currentTime(query=True) == 750.0

        cmds.playbackOptions(
            selectionVisible=True,
            selectionStartTime=395,
            selectionEndTime=405,
        )
        clip_widget._refresh_pose_keys_ui()
        assert clip_widget.generate_selection_button.isEnabled()
        assert "395–405" in clip_widget.generate_selection_button.toolTip()
        assert "without Clip-boundary clamping" in clip_widget.generate_selection_button.toolTip()
        cmds.playbackOptions(selectionVisible=False)
        clip_widget._refresh_pose_keys_ui()
        assert not clip_widget.generate_selection_button.isEnabled()

        # Exercise the UI controller route (direct slot, no synthetic click).
        clip_widget.sync_selected()
        assert clip_widget.table.item(0, clip_widget.COL_SYNC).text() == "Synced"
        exporter_nodes = cmds.ls(type="gameFbxExporter") or []
        animation_presets = [
            node
            for node in exporter_nodes
            if cmds.getAttr(node + ".exportTypeIndex") == 2
        ]
        assert len(animation_presets) == 1
        assert cmds.getAttr(animation_presets[0] + ".animClips[0].animClipName") == "UI Clip"
        assert cmds.getAttr(animation_presets[0] + ".animClips[0].animClipStart") == 401
        assert cmds.getAttr(animation_presets[0] + ".animClips[0].animClipEnd") == 420
    else:
        assert clip_widget.table.rowCount() == 1

    assert len(window._scene_callbacks) == 6
    assert len(window._extended_scene_callbacks) == 3
    clip_widget.shutdown()
    assert not clip_widget._scene_callbacks
    assert not clip_widget._pose_status_timer.isActive()
    clip_widget.close()
    clip_widget.deleteLater()
    window.shutdown()
    assert not window._scene_callbacks
    assert not window._extended_scene_callbacks
    window.close()
    window.deleteLater()
    app.processEvents()

print("MOTIONMAKER_EXTENDED_UI_LIFECYCLE_OK")
