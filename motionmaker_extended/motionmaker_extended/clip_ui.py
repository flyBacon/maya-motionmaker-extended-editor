"""Qt table/controller for MotionMaker Extended Animation Clip records."""

from __future__ import annotations

from copy import deepcopy
from functools import partial

import maya.OpenMaya as om
import maya.cmds as cmds
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from . import (
    authoring_batch,
    clip_delete,
    clip_manager,
    clip_duplicate,
    clip_highlight,
    game_exporter,
    motion_trails,
    multigenerator,
    path_authoring,
    pose_keys,
    reference_mesh,
    root_guide,
    root_motion,
    ui_style,
    viewport_focus,
    workspace_mode,
)


class ExportCheckHeader(QtWidgets.QHeaderView):
    """Compact real checkbox painted in the export-selection header."""

    def __init__(self, orientation, parent=None, check_section=0):
        super().__init__(orientation, parent)
        self.check_section = int(check_section)

    def paintSection(self, painter, rect, logical_index):
        super().paintSection(painter, rect, logical_index)
        if logical_index != self.check_section:
            return
        state = self.model().headerData(
            logical_index,
            self.orientation(),
            QtCore.Qt.CheckStateRole,
        )
        option = QtWidgets.QStyleOptionButton()
        option.state = QtWidgets.QStyle.State_Enabled
        if state == QtCore.Qt.Checked:
            option.state |= QtWidgets.QStyle.State_On
        elif state == QtCore.Qt.PartiallyChecked:
            option.state |= QtWidgets.QStyle.State_NoChange
        else:
            option.state |= QtWidgets.QStyle.State_Off
        indicator = self.style().subElementRect(
            QtWidgets.QStyle.SE_CheckBoxIndicator,
            option,
            self,
        )
        option.rect = QtCore.QRect(
            rect.center().x() - indicator.width() // 2,
            rect.center().y() - indicator.height() // 2,
            indicator.width(),
            indicator.height(),
        )
        self.style().drawControl(
            QtWidgets.QStyle.CE_CheckBox,
            option,
            painter,
            self,
        )


class _ClipNameItem(QtWidgets.QTableWidgetItem):
    """Presentation rank only; Qt moves the entire row, including cell widgets."""
    sort_rank = 0

    def __lt__(self, other):
        return self.sort_rank < other.sort_rank


class _ClipTable(QtWidgets.QTableWidget):
    """Expose physical row presses before Qt applies ExtendedSelection."""

    authoringMousePress = QtCore.Signal(int, int, object)

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if index.isValid():
            self.authoringMousePress.emit(index.row(), index.column(), event.modifiers())
        super().mousePressEvent(event)


class _AuthoringSelectionDelegate(QtWidgets.QStyledItemDelegate):
    """Give the primary row a stronger blue than secondary selections."""

    PRIMARY = QtGui.QColor("#416a80")
    SECONDARY = QtGui.QColor("#364c58")

    def paint(self, painter, option, index):
        if option.state & QtWidgets.QStyle.State_Selected:
            table = self.parent()
            item = table.item(index.row(), ClipManagerWidget.COL_NAME)
            record_id = item.data(QtCore.Qt.UserRole) if item else ""
            option = QtWidgets.QStyleOptionViewItem(option)
            option.palette.setColor(
                QtGui.QPalette.Highlight,
                self.PRIMARY
                if record_id == table.property("mmePrimaryRecordId")
                else self.SECONDARY,
            )
            option.palette.setColor(QtGui.QPalette.HighlightedText, QtGui.QColor("#f0f3f5"))
        super().paint(painter, option, index)


class ClipManagerWidget(QtWidgets.QWidget):
    """Editable Clip table backed by scene-persistent Extended metadata."""

    COL_EXPORT = 0
    COL_NAME = 1
    COL_PRE = 2
    COL_START = 3
    COL_END = 4
    COL_POST = 5
    COL_DURATION = 6
    COL_GENERATOR = 7
    COL_ACTION_STYLE = 8
    COL_PREP = 9
    COL_SYNC = 10

    def __init__(self, stock_editor, parent=None):
        super().__init__(parent)
        self.stock_editor = stock_editor
        self._recover_temporary_export_builds()
        self.manager = clip_manager.ClipManager()
        self._table_sort = "timeline"
        self._refreshing = False
        self._refresh_pending = False
        self._reload_pending = False
        self._pose_refresh_pending = False
        self._shutdown = False
        self._last_focused_record_id = ""
        self._last_hierarchy_selection_succeeded = False
        self._selection_guard_prior = None
        self._selection_guard_release_scheduled = False
        self._root_motion_message = ""
        self._authoring_selected_ids = set()
        self._primary_record_id = ""
        self._selection_anchor_id = ""
        self._pending_primary_record_id = ""
        self._rebase_aggregate_state = QtCore.Qt.CheckState.Unchecked
        self._scene_callbacks = []
        self._viewport_focus = viewport_focus.ViewportFocusController(self)
        self._workspace_mode = workspace_mode.WorkspaceModeController()
        self._clip_highlight = clip_highlight.ClipHighlight()
        self._build_ui()
        self._set_trail_visible(self.create_trail_checkbox.isChecked())
        self._install_callbacks()
        # MotionMaker's process-global Pose Clipboard exposes no changed
        # callback.  A parent-owned low-frequency timer is the only non-patched
        # way to notice Stock Key-menu copies without requiring Refresh.
        self._pose_status_timer = QtCore.QTimer(self)
        self._pose_status_timer.setInterval(750)
        self._pose_status_timer.timeout.connect(self.schedule_pose_keys_refresh)
        self._pose_status_timer.start()
        self.refresh()

        # The hierarchy's delete action consults this service before planning a
        # Generator deletion. Direct cmds.delete remains Maya's responsibility.
        self.stock_editor.outliner_view._motionmaker_extended_clip_manager = self.manager
        self.stock_editor.outliner_view._motionmaker_extended_clip_widget = self

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(4, 6, 4, 8)
        root.setSpacing(6)

        group = QtWidgets.QGroupBox("Animation Clips")
        layout = QtWidgets.QVBoxLayout(group)
        layout.setContentsMargins(4, 6, 4, 6)
        self.table = _ClipTable(0, 11)
        self.table.setHorizontalHeader(
            ExportCheckHeader(
                QtCore.Qt.Horizontal,
                self.table,
                check_section=self.COL_EXPORT,
            )
        )
        self.table.setHorizontalHeaderLabels(
            [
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
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.table.setItemDelegate(_AuthoringSelectionDelegate(self.table))
        # QTableWidget's default EditKeyPressed trigger lets W/E/R/S begin an
        # editor on the current Name/Start/End item. Authoring hotkeys must go
        # to Maya; text/number editing is intentionally double-click only.
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setMinimumSectionSize(20)
        for column in range(self.table.columnCount()):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.Interactive)
        header.setSectionResizeMode(self.COL_GENERATOR, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(self.COL_EXPORT, QtWidgets.QHeaderView.Fixed)
        export_header = self.table.horizontalHeaderItem(self.COL_EXPORT)
        export_header.setToolTip("Select all / deselect all Game Exporter Clips")
        export_header.setCheckState(QtCore.Qt.Checked)
        header.sectionClicked.connect(self._header_clicked)
        widths = {
            self.COL_EXPORT: 20,
            self.COL_NAME: 138,
            self.COL_PRE: 62,
            self.COL_START: 62,
            self.COL_END: 62,
            self.COL_POST: 62,
            self.COL_DURATION: 100,
            self.COL_ACTION_STYLE: 94,
            self.COL_PREP: 58,
            self.COL_SYNC: 64,
        }
        for column, width in widths.items():
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.authoringMousePress.connect(self._before_authoring_mouse_press)
        self.table.cellClicked.connect(self._cell_clicked)
        layout.addWidget(self.table)

        mode_row = QtWidgets.QHBoxLayout()
        self.mode_label = QtWidgets.QLabel("Current Mode:")
        self.mode_label.setStyleSheet("color: #9a9a9a; font-weight: bold;")
        self.add_button = QtWidgets.QPushButton("Add Clip")
        self.duration_label = QtWidgets.QLabel("Duration:")
        self.duration_spin = QtWidgets.QSpinBox()
        self.duration_spin.setRange(1, 1000000)
        self.duration_spin.setValue(int(clip_manager.DEFAULT_CLIP_LENGTH))
        self.duration_spin.setSuffix(" frames")
        self.duration_spin.setFixedWidth(105)
        self.duration_spin.setToolTip(
            "Inclusive output frame count used only for the next new Clip."
        )
        self.create_trail_checkbox = QtWidgets.QCheckBox("Extended Motion Trail")
        self.create_trail_checkbox.setChecked(True)
        self.create_trail_checkbox.setToolTip(
            "Show/hide the one scene-wide Extended-owned Motion Trail. The trail "
            "is always maintained and retargeted even while hidden."
        )
        self.timeline_button = QtWidgets.QPushButton("Manage Timeline…")
        self.timeline_button.clicked.connect(self.manage_timeline)
        self.duplicate_button = QtWidgets.QPushButton("Duplicate Clip")
        self.duplicate_button.setToolTip(
            "Duplicate Clip metadata, Path keys and Pre–Start pose history. "
            "Generated output, Root Motion and export data are not copied."
        )
        self.duplicate_button.setEnabled(False)
        self.mirror_path_button = QtWidgets.QPushButton("Mirror Path")
        self.mirror_path_button.setToolTip(
            "Mirror existing current-Clip Path keys across the selected world axis."
        )
        self.mirror_path_button.setEnabled(False)
        self.mirror_axis_combo = QtWidgets.QComboBox()
        self.mirror_axis_combo.addItems(path_authoring.MIRROR_AXES)
        self.mirror_axis_combo.setCurrentText("Z")
        self.mirror_axis_combo.setFixedWidth(44)
        self.mirror_axis_combo.setToolTip(
            "Mirror axis. Z negates Path X; X negates Path Z. "
            "Changing this does not edit the scene."
        )
        self.mirror_axis_combo.setEnabled(False)
        self.delete_button = QtWidgets.QPushButton("Delete Clip")
        self.delete_button.setToolTip(
            "Remove the Clip record and its managed animation ranges while "
            "preserving shared rigs, Paths and Character hierarchy."
        )
        self.extract_root_button = QtWidgets.QPushButton("Extract Root Motion")
        self.extract_root_button.setToolTip(
            "Create/update this Clip's persistent editable Root Motion Guide. "
            "This does not Bake the canonical export skeleton."
        )
        self.extract_root_button.setEnabled(False)
        self.bake_root_button = QtWidgets.QPushButton("Bake Root Motion")
        self.bake_root_button.setToolTip(
            "Bake the existing editable Root Motion Guide into the canonical "
            "56-joint export skeleton. Bake never re-extracts automatically."
        )
        self.bake_root_button.setEnabled(False)
        self.simplify_root_button = QtWidgets.QPushButton("Simplify Range")
        self.simplify_root_button.setEnabled(False)
        self.simplify_root_button.setToolTip(
            "In ROOT MOTION mode, Shift-select a Time Slider range inside the "
            "Clip and select Root Guide keys in Graph Editor. Uses Maya's native "
            "filterCurve simplify; no custom smoothing or marker protection."
        )
        self.guide_status_label = QtWidgets.QLabel("Guide: —")
        self.guide_status_label.setStyleSheet("color: #9a9a9a;")
        self.guide_marker_label = QtWidgets.QLabel("")
        self.guide_marker_label.setStyleSheet("color: #9a9a9a;")
        self.rebase_start_checkbox = QtWidgets.QCheckBox("Rebase Root at Clip Start")
        self.rebase_start_checkbox.setToolTip(
            "During Bake Root Motion, remove the Clip Start-frame authored Guide root "
            "translation and yaw from the entire exported skeleton. This changes "
            "export-space placement, not the pose. Stored per Clip; default is Off."
        )
        self.rebase_start_checkbox.setEnabled(False)
        self.maintenance_button = QtWidgets.QToolButton()
        self.maintenance_button.setText("Maintenance")
        self.maintenance_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        maintenance_menu = QtWidgets.QMenu(self.maintenance_button)
        self.rebuild_reference_action = maintenance_menu.addAction(
            "Rebuild Reference Mesh"
        )
        self.rebuild_reference_action.setToolTip(
            "Explicitly repair/rebuild the current Character's active-resolution "
            "reference asset (legacy/stale/deleted/Resolution change)."
        )
        self.maintenance_button.setMenu(maintenance_menu)
        self.generate_button = QtWidgets.QPushButton("(Re)Generate Clip")
        self.generate_selection_button = QtWidgets.QPushButton(
            "(Re)Generate Selection"
        )
        self.generate_selection_button.setEnabled(False)
        self.generate_selection_button.setToolTip(
            "Shift-select an explicit Time Slider range inside the selected "
            "Clip output Start–End."
        )
        self.delete_clip_keys_button = QtWidgets.QPushButton("Clear Clip Keys")
        self.delete_clip_keys_button.clicked.connect(self.delete_clip_keys)
        self.sync_button = QtWidgets.QPushButton("Sync Selected")
        self.sync_button.setToolTip(
            "Sync checked Clips and remove unchecked Extended-owned exporter rows."
        )
        self.mode_label.setText("MODE")
        self.animation_mode_button = QtWidgets.QPushButton("ANIMATION")
        self.root_motion_mode_button = QtWidgets.QPushButton("ROOT MOTION")
        self.mode_group = QtWidgets.QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for button in (self.animation_mode_button, self.root_motion_mode_button):
            button.setCheckable(True)
            self.mode_group.addButton(button)
        self.animation_mode_button.setChecked(True)
        self.animation_mode_button.setToolTip(
            "Animation authoring: frame Pre–Post, select Path, show Path Trail."
        )
        self.root_motion_mode_button.setToolTip(
            "Root Motion authoring: frame Start–End, select editable Root Guide, "
            "show Root Trail. Switching mode never Extracts or Bakes."
        )
        self.open_game_exporter_button = QtWidgets.QPushButton("Open Game Exporter")
        self.open_game_exporter_button.setToolTip(
            "Open/raise Maya's shipped Game Exporter and set current time to -1. "
            "No Sync, Prepare, Generate, preset change, or export is performed."
        )
        self.add_button.clicked.connect(self.add_clip)
        self.duplicate_button.clicked.connect(self.duplicate_selected)
        self.mirror_path_button.clicked.connect(self.mirror_selected_path)
        self.create_trail_checkbox.toggled.connect(self._set_trail_visible)
        self.delete_button.clicked.connect(self.delete_selected)
        self.extract_root_button.clicked.connect(self.extract_root_motion)
        self.bake_root_button.clicked.connect(self.bake_root_motion)
        self.simplify_root_button.clicked.connect(self.simplify_root_range)
        self.rebase_start_checkbox.clicked.connect(self._rebase_start_clicked)
        self.rebuild_reference_action.triggered.connect(self.prepare_reference_mesh)
        self.generate_button.clicked.connect(self.generate_selected)
        self.generate_selection_button.clicked.connect(self.generate_selection)
        self.sync_button.clicked.connect(self.sync_selected)
        self.animation_mode_button.clicked.connect(
            lambda: self._set_workspace_mode(workspace_mode.ANIMATION)
        )
        self.root_motion_mode_button.clicked.connect(
            lambda: self._set_workspace_mode(workspace_mode.ROOT_MOTION)
        )
        self.open_game_exporter_button.clicked.connect(self.open_game_exporter)
        row_label_texts = (
            "MODE", "CLIPS", "GENERATE", "CLIPBOARD", "ROOT MOTION", "EXPORT"
        )
        label_font = QtGui.QFont(self.mode_label.font())
        label_font.setBold(True)
        metrics = QtGui.QFontMetrics(label_font)
        action_label_width = max(metrics.horizontalAdvance(text) for text in row_label_texts) + 8
        self.mode_label.setFixedWidth(action_label_width)
        self.mode_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        mode_row.addWidget(self.mode_label)
        mode_row.addWidget(self._action_separator())
        mode_row.addWidget(self.animation_mode_button)
        mode_row.addWidget(self.root_motion_mode_button)
        mode_row.addStretch(1)
        mode_row.addWidget(self.timeline_button)
        mode_row.addWidget(self.create_trail_checkbox)
        layout.addLayout(mode_row)

        clips_buttons = QtWidgets.QHBoxLayout()
        self.clips_label = self._action_row_label("CLIPS", action_label_width)
        clips_buttons.addWidget(self.clips_label)
        clips_buttons.addWidget(self._action_separator())
        clips_buttons.addWidget(self.add_button)
        clips_buttons.addWidget(self.duration_label)
        clips_buttons.addWidget(self.duration_spin)
        clips_buttons.addWidget(self.duplicate_button)
        clips_buttons.addWidget(self.mirror_path_button)
        clips_buttons.addWidget(self.mirror_axis_combo)
        clips_buttons.addStretch(1)
        clips_buttons.addWidget(self.delete_button)
        layout.addLayout(clips_buttons)

        generate_buttons = QtWidgets.QHBoxLayout()
        self.generate_label = self._action_row_label("GENERATE", action_label_width)
        generate_buttons.addWidget(self.generate_label)
        generate_buttons.addWidget(self._action_separator())
        generate_buttons.addWidget(self.generate_button)
        generate_buttons.addWidget(self.generate_selection_button)
        generate_buttons.addStretch(1)
        generate_buttons.addWidget(self.delete_clip_keys_button)
        layout.addLayout(generate_buttons)

        pose_buttons = QtWidgets.QHBoxLayout()
        self.pose_keys_label = self._action_row_label("CLIPBOARD", action_label_width)
        self.clipboard_status_label = QtWidgets.QLabel("Empty")
        self.clipboard_status_label.setMinimumWidth(56)
        self.clipboard_status_label.setMaximumWidth(90)
        self.clipboard_status_label.setSizePolicy(
            QtWidgets.QSizePolicy.Maximum,
            QtWidgets.QSizePolicy.Preferred,
        )
        self.clipboard_status_label.setStyleSheet("color: #9a9a9a;")
        self.copy_selection_button = QtWidgets.QPushButton("Copy Selection")
        self.copy_poses_button = QtWidgets.QPushButton("Copy Poses")
        # Compact while retaining room for a four-digit range such as 1234–5678.
        self.copy_poses_button.setFixedWidth(138)
        self.smart_paste_button = QtWidgets.QPushButton("Paste Pose")
        self.smart_paste_button.setFixedWidth(112)
        self.paste_initial_pose_button = QtWidgets.QPushButton("Paste Init. Pose")
        self.paste_initial_pose_button.setFixedWidth(108)
        ui_style.apply_button_roles(
            (
                (self.add_button, "clip_primary"),
                (self.duplicate_button, "clip_secondary"),
                (self.mirror_path_button, "clip_secondary"),
                (self.delete_button, "destructive"),
                (self.generate_button, "generate_primary"),
                (self.generate_selection_button, "generate_secondary"),
                (self.delete_clip_keys_button, "destructive"),
                (self.copy_selection_button, "copy_secondary"),
                (self.copy_poses_button, "copy_primary"),
                (self.smart_paste_button, "paste_primary"),
                (self.paste_initial_pose_button, "paste_secondary"),
                (self.extract_root_button, "root_primary"),
                (self.bake_root_button, "root_primary"),
            )
        )
        self.placement_combo = QtWidgets.QComboBox()
        self.placement_combo.addItem(
            "All on Path", pose_keys.PLACEMENT_ALL_ON_PATH
        )
        self.placement_combo.addItem(
            "Relative to Anchor", pose_keys.PLACEMENT_RELATIVE_TO_ANCHOR
        )
        self.placement_combo.setFixedWidth(132)
        pose_settings = QtCore.QSettings("MotionMakerExtended", "ClipManager")
        placement = pose_settings.value(
            "poseKeysPlacement", pose_keys.PLACEMENT_ALL_ON_PATH
        )
        placement_index = self.placement_combo.findData(placement)
        self.placement_combo.setCurrentIndex(max(0, placement_index))
        self._placement_tooltip = (
            "Stock MotionMaker Placement. All on Path uses native :single; "
            "Relative to Anchor Point uses native :group. Anchor is always Back."
        )
        self.placement_combo.setToolTip(self._placement_tooltip)
        self.copy_selection_button.clicked.connect(self.copy_selection)
        self.copy_poses_button.clicked.connect(self.copy_poses)
        self.smart_paste_button.clicked.connect(self.smart_paste)
        self.paste_initial_pose_button.clicked.connect(self.paste_initial_pose)
        self.placement_combo.currentIndexChanged.connect(self._placement_changed)
        pose_buttons.addWidget(self.pose_keys_label)
        pose_buttons.addWidget(self._action_separator())
        pose_buttons.addWidget(self.clipboard_status_label)
        pose_buttons.addWidget(self._action_separator())
        pose_buttons.addWidget(self.copy_selection_button)
        pose_buttons.addWidget(self.copy_poses_button)
        pose_buttons.addWidget(self._action_separator())
        pose_buttons.addWidget(self.smart_paste_button)
        pose_buttons.addWidget(self.paste_initial_pose_button)
        pose_buttons.addWidget(self.placement_combo)
        pose_buttons.addStretch(1)
        layout.addLayout(pose_buttons)

        root_motion_buttons = QtWidgets.QHBoxLayout()
        self.root_motion_label = self._action_row_label("ROOT MOTION", action_label_width)
        root_motion_buttons.addWidget(self.root_motion_label)
        root_motion_buttons.addWidget(self._action_separator())
        root_motion_buttons.addWidget(self.extract_root_button)
        root_motion_buttons.addWidget(self.bake_root_button)
        root_motion_buttons.addWidget(self.simplify_root_button)
        root_motion_buttons.addWidget(self.rebase_start_checkbox)
        root_motion_buttons.addWidget(self._action_separator())
        root_motion_buttons.addWidget(self.guide_status_label)
        root_motion_buttons.addWidget(self.guide_marker_label)
        root_motion_buttons.addStretch(1)
        layout.addLayout(root_motion_buttons)

        export_buttons = QtWidgets.QHBoxLayout()
        self.export_label = self._action_row_label("EXPORT", action_label_width)
        export_buttons.addWidget(self.export_label)
        export_buttons.addWidget(self._action_separator())
        export_buttons.addWidget(self.sync_button)
        export_buttons.addWidget(self.open_game_exporter_button)
        export_buttons.addWidget(self.maintenance_button)
        export_buttons.addStretch(1)
        layout.addLayout(export_buttons)

        self.summary = QtWidgets.QLabel()
        self.summary.setStyleSheet("color: #9a9a9a;")
        layout.addWidget(self.summary)
        root.addWidget(group)

        # Maya workspaceControls can otherwise squeeze a nested row below its
        # QLayout minimum and visually stack the Smart Copy button over the next
        # separator. Make the narrowest allowed dock exactly wide enough for the
        # longest complete controls row.
        self._action_row_layouts = (
            mode_row,
            clips_buttons,
            generate_buttons,
            pose_buttons,
            root_motion_buttons,
            export_buttons,
        )
        layout.activate()
        action_minimum = max(
            row.minimumSize().width() for row in self._action_row_layouts
        )
        group_margins = layout.contentsMargins()
        root_margins = root.contentsMargins()
        group_width = (
            action_minimum
            + group_margins.left()
            + group_margins.right()
            + 4
        )
        group.setMinimumWidth(group_width)
        self.setMinimumWidth(
            group_width + root_margins.left() + root_margins.right()
        )

    @staticmethod
    def _action_row_label(text, width):
        label = QtWidgets.QLabel(text)
        label.setFixedWidth(int(width))
        label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        label.setStyleSheet("color: #9a9a9a; font-weight: bold;")
        return label

    @staticmethod
    def _action_separator():
        separator = QtWidgets.QFrame()
        separator.setFrameShape(QtWidgets.QFrame.VLine)
        separator.setFrameShadow(QtWidgets.QFrame.Sunken)
        separator.setFixedWidth(8)
        return separator

    def _install_callbacks(self):
        self._scene_callbacks = [
            om.MSceneMessage.addCallback(om.MSceneMessage.kBeforeOpen, _clip_before_scene_change, self),
            om.MSceneMessage.addCallback(om.MSceneMessage.kBeforeNew, _clip_before_scene_change, self),
            om.MDGMessage.addTimeChangeCallback(_clip_time_changed, self),
            om.MSceneMessage.addCallback(
                om.MSceneMessage.kAfterOpen, _clip_scene_reloaded, self
            ),
            om.MSceneMessage.addCallback(
                om.MSceneMessage.kAfterNew, _clip_scene_reloaded, self
            ),
            om.MDGMessage.addNodeAddedCallback(
                _clip_scene_structure_changed, "momaGenerator", self
            ),
            om.MDGMessage.addNodeRemovedCallback(
                _clip_scene_structure_changed, "momaGenerator", self
            ),
            om.MDGMessage.addNodeAddedCallback(
                _clip_scene_structure_changed, "momaActionControl", self
            ),
            om.MDGMessage.addNodeRemovedCallback(
                _clip_scene_structure_changed, "momaActionControl", self
            ),
        ]
        for event_name, callback in (
            ("NameChanged", _clip_name_changed),
            ("timeUnitChanged", _clip_time_unit_changed),
        ):
            try:
                self._scene_callbacks.append(
                    om.MEventMessage.addEventCallback(event_name, callback, self)
                )
            except Exception:
                # UUIDs remain rename-safe; reload/show and other scene callbacks
                # still re-derive FPS context if this optional event is absent.
                pass

    @QtCore.Slot()
    def reload(self):
        if self._shutdown:
            return
        try:
            self._root_motion_message = ""
            self._recover_temporary_export_builds()
            self._workspace_mode.reset_for_scene_change()
            self._authoring_selected_ids.clear()
            self._primary_record_id = ""
            self._selection_anchor_id = ""
            self.animation_mode_button.setChecked(True)
            self.manager.load()
            self.refresh()
        except Exception as exc:
            self._show_error("Load Clips", exc)

    def _recover_temporary_export_builds(self):
        """Clean crash-orphaned shadow rigs before deriving Clip Prep state."""

        try:
            report = root_motion.recover_orphan_temp_rigs()
        except Exception as exc:
            cmds.warning(
                "MotionMaker Extended could not inspect temporary export rigs: "
                f"{exc}"
            )
            return
        if report.deleted_roots:
            print(
                "[MOTION MAKER EXTENDED] Recovered "
                f"{len(report.deleted_roots)} orphan temporary export rig(s)."
            )
        if report.skipped_roots:
            cmds.warning(
                "MotionMaker Extended left temporary-marked rig(s) untouched "
                "because they are objectSet members: "
                + ", ".join(report.skipped_roots)
            )

    @QtCore.Slot()
    def refresh(self):
        if self._shutdown:
            return
        viewport_anchor = self._capture_table_viewport()
        selected_ids = set(self._authoring_selected_ids)
        primary_id = self._primary_record_id
        self._workspace_mode.refresh()
        self._refreshing = True
        try:
            self.table.setRowCount(0)
            for record in self._ordered_table_records():
                self._append_record_row(record)
            self._update_sort_indicator()
            self._update_export_header()
            fps = clip_manager.scene_fps()
            context = clip_manager.context_frames()
            selected_count = len(self.manager.export_selected_records())
            summary = (
                f"{len(self.manager.records)} Clip(s), {selected_count} export selected — "
                "1 s pre/post = "
                f"{_format_frame(context)} frames @ {_format_fps(fps)} fps — "
                "reserved ranges protected per Character"
            )
            if len(self._authoring_selected_ids) > 1:
                summary = (
                    f"{len(self._authoring_selected_ids)} Clips selected for authoring — "
                    + summary
                )
            if self._root_motion_message:
                summary += "\n" + self._root_motion_message
            character = self._current_character()
            if character:
                try:
                    reference_status = reference_mesh.reference_mesh_status(character)
                    if reference_status.group and reference_status.stale:
                        summary += (
                            "\nReference Mesh Stale: prepared "
                            f"{reference_status.prepared_resolution}, current "
                            f"{reference_status.current_resolution}; use Maintenance → "
                            "Rebuild Reference Mesh."
                        )
                except Exception:
                    pass
            self.summary.setText(summary)
            self._restore_authoring_selection(selected_ids, primary_id)
            record = self.selected_record()
            guide_state = (
                root_guide.state(self.manager, record)
                if record
                else root_guide.RootGuideState(
                    root_guide.GUIDE_STATE_MISSING, "—", "Select a Clip."
                )
            )
            self.extract_root_button.setText(
                "Re-extract Root Motion"
                if guide_state.state != root_guide.GUIDE_STATE_MISSING
                else "Extract Root Motion"
            )
            self.guide_status_label.setText(f"Guide: {guide_state.label}")
            self.guide_status_label.setToolTip(guide_state.detail)
            self._refresh_guide_markers(guide_state.guide, record)
            self._refresh_simplify_button(record, guide_state.guide)
            self._refresh_rebase_start_checkbox()
            self.rebuild_reference_action.setEnabled(bool(self._current_character()))
            self._refresh_pose_keys_ui()
            self._refresh_batch_action_buttons()
            self._restore_table_viewport(viewport_anchor)
        finally:
            self._refreshing = False
        self._update_clip_highlight()

    def _capture_table_viewport(self):
        """Remember the top logical record and its pixel offset before rebuild."""

        row_ids = tuple(
            self._record_id_for_row(row) for row in range(self.table.rowCount())
        )
        top_row = self.table.rowAt(0)
        if top_row < 0 and row_ids:
            top_row = 0
        record_id = (
            self._record_id_for_row(top_row)
            if 0 <= top_row < len(row_ids)
            else ""
        )
        offset = 0
        if record_id:
            index = self.table.model().index(top_row, self.COL_NAME)
            offset = self.table.visualRect(index).top()
        return {
            "record_id": record_id,
            "offset": int(offset),
            "row_ids": row_ids,
            "scroll": int(self.table.verticalScrollBar().value()),
        }

    def _restore_table_viewport(self, anchor):
        """Restore the same record/pixel position, or its nearest survivor."""

        if not anchor or self.table.rowCount() == 0:
            return
        live_rows = {
            self._record_id_for_row(row): row for row in range(self.table.rowCount())
        }
        record_id = anchor.get("record_id", "")
        if record_id not in live_rows:
            old_ids = tuple(anchor.get("row_ids", ()))
            try:
                old_index = old_ids.index(record_id)
            except ValueError:
                old_index = -1
            candidates = []
            if old_index >= 0:
                for distance in range(1, len(old_ids) + 1):
                    # Prefer the following row so deleting the top visible Clip
                    # leaves the next timeline/name item at the same location.
                    for index in (old_index + distance, old_index - distance):
                        if 0 <= index < len(old_ids):
                            candidates.append(old_ids[index])
            record_id = next(
                (candidate for candidate in candidates if candidate in live_rows),
                "",
            )
        if not record_id:
            bar = self.table.verticalScrollBar()
            bar.setValue(min(int(anchor.get("scroll", 0)), bar.maximum()))
            return
        index = self.table.model().index(live_rows[record_id], self.COL_NAME)
        self.table.doItemsLayout()
        self.table.scrollTo(index, QtWidgets.QAbstractItemView.PositionAtTop)
        current_top = self.table.visualRect(index).top()
        bar = self.table.verticalScrollBar()
        bar.setValue(
            max(
                bar.minimum(),
                min(
                    bar.maximum(),
                    bar.value() + current_top - int(anchor.get("offset", 0)),
                ),
            )
        )

    def _update_clip_highlight(self):
        record = self.selected_record()
        self._refresh_batch_action_buttons()
        self._clip_highlight.update(record, animation=not self._workspace_mode.is_root_motion)

    def _refresh_batch_action_buttons(self):
        records = self.authoring_records()
        has_records = bool(records)
        valid = has_records and all(self.manager.status(record) == "OK" for record in records)
        mirror_valid = valid
        if mirror_valid:
            for record in records:
                try:
                    resolved = self.manager.resolve(record)
                    if not clip_manager.path_for_generator(resolved.generator):
                        mirror_valid = False
                        break
                except Exception:
                    mirror_valid = False
                    break
        bake_valid = valid and all(
            root_guide.state(self.manager, record).state == root_guide.GUIDE_STATE_CURRENT
            for record in records
        )
        self.duplicate_button.setEnabled(valid)
        self.mirror_path_button.setEnabled(mirror_valid)
        self.mirror_axis_combo.setEnabled(mirror_valid)
        self.delete_button.setEnabled(has_records)
        self.delete_clip_keys_button.setEnabled(valid)
        self.extract_root_button.setEnabled(valid)
        self.bake_root_button.setEnabled(bake_valid)

    def _refresh_guide_markers(self, guide: str, record=None):
        if not guide:
            self.guide_marker_label.setText("")
            self.guide_marker_label.setToolTip(
                "No automatic Jump semantic markers; Extract Root Motion first."
            )
            return
        try:
            metadata = root_guide.metadata_for_record(
                guide, record, required=False
            ) if record else {}
            values = (
                metadata.get("auto_takeoff"),
                metadata.get("auto_peak"),
                metadata.get("auto_landing"),
            )
            if any(value is None for value in values):
                self.guide_marker_label.setText("Auto: —")
                self.guide_marker_label.setToolTip(
                    "No validated automatic Jump markers. The Guide remains fully editable."
                )
                return
            takeoff, peak, landing = values
            self.guide_marker_label.setText(
                "Auto: T " + _format_frame(takeoff)
                + " · P " + _format_frame(peak)
                + " · L " + _format_frame(landing)
            )
            self.guide_marker_label.setToolTip(
                "Automatic hints only: Takeoff / relative J(t) Peak / Landing. "
                "Peak is not the highest final world-space Root Y."
            )
        except Exception as exc:
            self.guide_marker_label.setText("Auto: Invalid")
            self.guide_marker_label.setToolTip(str(exc))

    def _refresh_simplify_button(self, record, guide: str):
        enabled = False
        detail = (
            "In ROOT MOTION mode, Shift-select a Time Slider range inside the "
            "Clip and select Root Guide keys in Graph Editor."
        )
        if self._workspace_mode.is_root_motion and guide and record:
            selected = pose_keys.time_slider_selection_range()
            if selected is None:
                detail = "Shift-select an explicit Time Slider range first."
            elif (
                selected[0] < float(record.start_frame) - 1.0e-6
                or selected[1] > float(record.end_frame) + 1.0e-6
            ):
                detail = "The selected range must stay inside this Clip Start–End."
            elif not root_guide.has_segment(guide, record):
                detail = "Extract Root Motion for this Clip first."
            else:
                enabled = True
                detail = (
                    f"Simplify selected Root Guide keys in frames "
                    f"{_format_frame(selected[0])}–{_format_frame(selected[1])} "
                    "using Maya filterCurve."
                )
        self.simplify_root_button.setEnabled(enabled)
        self.simplify_root_button.setToolTip(detail)

    def schedule_refresh(self, reload_records=False):
        if self._shutdown:
            return
        self._reload_pending = self._reload_pending or reload_records
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QtCore.QTimer.singleShot(0, self._run_scheduled_refresh)

    def schedule_pose_keys_refresh(self):
        if self._shutdown or self._pose_refresh_pending:
            return
        self._pose_refresh_pending = True
        QtCore.QTimer.singleShot(0, self._run_pose_keys_refresh)

    @QtCore.Slot()
    def _run_pose_keys_refresh(self):
        self._pose_refresh_pending = False
        if self._shutdown or not isValid(self):
            return
        self._refresh_pose_keys_ui()
        self._refresh_root_guide_ui()

    def _refresh_root_guide_ui(self):
        """Refresh lightweight Guide/Bake state after native curve edits.

        Maya's Graph Editor changes do not rebuild the Clip model.  The existing
        low-frequency authoring timer is sufficient to expose those edits as a
        stale canonical Bake without installing fragile per-animCurve callbacks.
        """

        record = self.selected_record()
        if record is None:
            self.extract_root_button.setEnabled(False)
            self.bake_root_button.setEnabled(False)
            self.simplify_root_button.setEnabled(False)
            self.guide_status_label.setText("Guide: —")
            self.guide_marker_label.setText("")
            return
        guide_state = root_guide.state(self.manager, record)
        prep = root_motion.preparation_state(self.manager, record)
        self.extract_root_button.setEnabled(True)
        self.extract_root_button.setText(
            "Re-extract Root Motion"
            if guide_state.state != root_guide.GUIDE_STATE_MISSING
            else "Extract Root Motion"
        )
        self.bake_root_button.setEnabled(
            guide_state.state == root_guide.GUIDE_STATE_CURRENT
        )
        self.guide_status_label.setText("Guide: " + guide_state.label)
        self.guide_status_label.setToolTip(guide_state.detail)
        self._refresh_guide_markers(guide_state.guide, record)
        self._refresh_simplify_button(record, guide_state.guide)
        self._refresh_batch_action_buttons()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.COL_NAME)
            if not item or item.data(QtCore.Qt.UserRole) != record.record_id:
                continue
            prep_item = self.table.item(row, self.COL_PREP)
            if prep_item:
                prep_item.setText(prep.label)
                prep_item.setToolTip(prep.detail)
                color = {
                    root_motion.PREP_READY: "#77b77a",
                    root_motion.PREP_EXTRACTED: "#7aa2d6",
                    root_motion.PREP_STALE: "#c9a55b",
                    root_motion.PREP_UNPREPARED: "#8a8a8a",
                    root_motion.PREP_INVALID: "#ff7b72",
                }.get(prep.state, "#8a8a8a")
                prep_item.setForeground(QtGui.QColor(color))
            break

    @QtCore.Slot()
    def _run_scheduled_refresh(self):
        self._refresh_pending = False
        if self._shutdown or not isValid(self):
            return
        reload_records = self._reload_pending
        self._reload_pending = False
        if reload_records:
            self.reload()
        else:
            self.refresh()

    def _append_record_row(self, record):
        row = self.table.rowCount()
        self.table.insertRow(row)

        export_item = QtWidgets.QTableWidgetItem()
        export_item.setFlags(
            QtCore.Qt.ItemIsEnabled
            | QtCore.Qt.ItemIsUserCheckable
        )
        export_item.setCheckState(
            QtCore.Qt.Checked
            if self.manager.is_export_selected(record)
            else QtCore.Qt.Unchecked
        )
        export_item.setTextAlignment(QtCore.Qt.AlignCenter)
        export_item.setToolTip("Include this Clip in Sync Selected")
        self.table.setItem(row, self.COL_EXPORT, export_item)

        name_item = _ClipNameItem(record.name)
        name_item.setData(QtCore.Qt.UserRole, record.record_id)
        self.table.setItem(row, self.COL_NAME, name_item)

        timing = self.manager.timing(record)
        time_values = {
            self.COL_PRE: timing.reserved_start,
            self.COL_START: record.start_frame,
            self.COL_END: record.end_frame,
            self.COL_POST: timing.reserved_end,
        }
        for column, value in time_values.items():
            item = QtWidgets.QTableWidgetItem(_format_frame(value))
            if column in (self.COL_PRE, self.COL_POST):
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                item.setForeground(QtGui.QColor("#8a8a8a"))
            item.setTextAlignment(QtCore.Qt.AlignCenter)
            self.table.setItem(row, column, item)

        duration_item = QtWidgets.QTableWidgetItem(
            f"{_format_frame(timing.duration_frames)} fr / "
            f"{timing.duration_seconds:.2f} s"
        )
        duration_item.setFlags(duration_item.flags() & ~QtCore.Qt.ItemIsEditable)
        duration_item.setTextAlignment(QtCore.Qt.AlignCenter)
        self.table.setItem(row, self.COL_DURATION, duration_item)

        generator_combo = QtWidgets.QComboBox()
        self._populate_generator_combo(generator_combo, record)
        generator_combo.setProperty("record_id", record.record_id)
        generator_combo.currentIndexChanged.connect(
            partial(self._generator_changed, generator_combo)
        )
        self.table.setCellWidget(row, self.COL_GENERATOR, generator_combo)

        action_combo = QtWidgets.QComboBox()
        self._populate_action_combo(action_combo, record)
        action_combo.setProperty("record_id", record.record_id)
        action_combo.currentIndexChanged.connect(
            partial(self._action_style_changed, action_combo)
        )
        self.table.setCellWidget(row, self.COL_ACTION_STYLE, action_combo)

        validation_status = self.manager.status(record)
        if validation_status == "OK":
            prep = root_motion.preparation_state(self.manager, record)
            prep_item = self._read_only_status_item(
                prep.label,
                prep.detail,
                {
                    root_motion.PREP_READY: "#77b77a",
                    root_motion.PREP_EXTRACTED: "#7aa2d6",
                    root_motion.PREP_STALE: "#c9a55b",
                    root_motion.PREP_UNPREPARED: "#8a8a8a",
                    root_motion.PREP_INVALID: "#ff7b72",
                }.get(prep.state, "#8a8a8a"),
            )
            sync_status = game_exporter.sync_status(self.manager, record)
            sync_label = {
                "Not Synced": "—",
                "Out of Sync": "Out",
                "Exporter Missing": "Missing",
                "Exporter Invalid": "Invalid",
                "Remove on Sync": "Remove",
                "Excluded": "Off",
                "Synced": "Synced",
            }.get(sync_status, sync_status)
            sync_color = (
                "#77b77a" if sync_status == "Synced"
                else "#8a8a8a" if sync_status in ("Not Synced", "Excluded")
                else "#c9a55b"
            )
            sync_item = self._read_only_status_item(
                sync_label,
                "Game Exporter: " + sync_status,
                sync_color,
            )
        else:
            prep_item = self._read_only_status_item(
                "Invalid", validation_status, "#ff7b72"
            )
            sync_item = self._read_only_status_item(
                "—",
                "Game Exporter sync is unavailable while this Clip is invalid.\n"
                + validation_status,
                "#8a8a8a",
            )
        self.table.setItem(row, self.COL_PREP, prep_item)
        self.table.setItem(row, self.COL_SYNC, sync_item)

    @staticmethod
    def _read_only_status_item(text, tooltip, color):
        item = QtWidgets.QTableWidgetItem(str(text))
        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
        item.setTextAlignment(QtCore.Qt.AlignCenter)
        item.setForeground(QtGui.QColor(color))
        item.setToolTip(str(tooltip))
        return item

    def _populate_generator_combo(self, combo, record):
        combo.blockSignals(True)
        try:
            current = clip_manager.resolve_uuid(
                record.generator_uuid, clip_manager.GENERATOR_NODE_TYPE
            )
            current_index = -1
            for generator in clip_manager.generator_nodes():
                character = clip_manager.character_for_generator(generator)
                label = (
                    f"{clip_manager.short_name(character)} / "
                    f"{clip_manager.short_name(generator)}"
                )
                generator_uuid = clip_manager.node_uuid(generator)
                combo.addItem(label, generator_uuid)
                if generator_uuid == record.generator_uuid:
                    current_index = combo.count() - 1
            if current_index < 0:
                combo.insertItem(0, "<missing Generator>", record.generator_uuid)
                combo.setItemData(0, QtGui.QColor("#ff7b72"), QtCore.Qt.ForegroundRole)
                current_index = 0
            combo.setCurrentIndex(current_index)
            combo.setToolTip(current or f"Missing UUID: {record.generator_uuid}")
        finally:
            combo.blockSignals(False)

    def _populate_action_combo(self, combo, record):
        combo.blockSignals(True)
        try:
            generator = clip_manager.resolve_uuid(
                record.generator_uuid, clip_manager.GENERATOR_NODE_TYPE
            )
            current_index = -1
            if generator:
                for _logical_index, action in clip_manager.action_style_nodes(generator):
                    action_uuid = clip_manager.node_uuid(action)
                    combo.addItem(clip_manager.action_style_display_name(action), action_uuid)
                    if action_uuid == record.action_style_uuid:
                        current_index = combo.count() - 1
            if current_index < 0:
                combo.insertItem(0, "<missing Action Style>", record.action_style_uuid)
                combo.setItemData(0, QtGui.QColor("#ff7b72"), QtCore.Qt.ForegroundRole)
                current_index = 0
            combo.setCurrentIndex(current_index)
            action = clip_manager.resolve_uuid(
                record.action_style_uuid, clip_manager.ACTION_CONTROL_NODE_TYPE
            )
            combo.setToolTip(action or f"Missing UUID: {record.action_style_uuid}")
        finally:
            combo.blockSignals(False)

    @QtCore.Slot()
    def manage_timeline(self):
        from .timeline_ui import TimelineManagerDialog
        try:
            self._timeline_dialog = TimelineManagerDialog(
                self.manager, on_applied=self.refresh, parent=self,
                generator_provider=self._timeline_generator, duration=self.duration_spin.value()
            )
            self._timeline_dialog.exec()
            self.duration_spin.setValue(self._timeline_dialog.duration_spin.value())
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Timeline Manager", str(exc))
        finally:
            dialog = getattr(self, "_timeline_dialog", None)
            if dialog is not None and isValid(dialog):
                dialog.deleteLater()
            self._timeline_dialog = None

    def _timeline_generator(self):
        generator = self.stock_editor.outliner_view.get_generator_node()
        if generator and cmds.objExists(generator):
            return generator
        generators = clip_manager.generator_nodes()
        return generators[0] if generators else ''

    def add_clip(self):
        try:
            generator = self.stock_editor.outliner_view.get_generator_node()
            if not generator or not cmds.objExists(generator):
                generators = clip_manager.generator_nodes()
                generator = generators[0] if generators else ""
            if not generator:
                raise clip_manager.ClipManagerError(
                    "No MotionMaker Generator is available. Create/select a Generator first."
                )
            actions = clip_manager.action_style_nodes(generator)
            if not actions:
                raise clip_manager.ClipManagerError(
                    "The selected Generator has no Action Style. Add one in the hierarchy first."
                )
            start, end = self.manager.next_available_range(
                generator, length=float(self.duration_spin.value())
            )
            record = self.manager.add(
                self._next_clip_name(), generator, actions[0][1], start, end
            )
            self.refresh()
            self._restore_selection(record.record_id)
            self.focus_selected()
        except Exception as exc:
            self._show_error("Add Clip", exc)

    def duplicate_selected(self):
        records = self.authoring_records()
        if not records:
            return
        try:
            self._require_same_character_batch(records)
            if len(records) == 1:
                def created_one(new_record):
                    self._authoring_selected_ids = {new_record.record_id}
                    self._primary_record_id = new_record.record_id
                    self._selection_anchor_id = new_record.record_id
                    self.refresh()
                    self.focus_selected()
                clip_duplicate.duplicate_clip(
                    self.manager, records[0].record_id, on_created=created_one
                )
                return
            else:
                plans = self._plan_batch_duplicates(records)
                plans_by_id = {
                    record.record_id: (target_range, name)
                    for record, target_range, name in plans
                }

                def duplicate_one(record):
                    target_range, name = plans_by_id[record.record_id]
                    return clip_duplicate.duplicate_clip(
                        self.manager,
                        record.record_id,
                        target_range=target_range,
                        target_name=name,
                    )

                created = self._run_authoring_records(
                    "Duplicate Clip",
                    "MotionMaker Extended Duplicate Clips",
                    records,
                    duplicate_one,
                )
                created_ids = [record.record_id for record in created]
            self.manager.load()
            self._authoring_selected_ids = set(created_ids)
            self._primary_record_id = created_ids[-1]
            self._selection_anchor_id = self._primary_record_id
            self.refresh()
            self.focus_selected()
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Duplicate Clip", exc)

    def _plan_batch_duplicates(self, records):
        planning = clip_manager.ClipManager(auto_load=False)
        planning.records = deepcopy(self.manager.records)
        names = {record.name for record in planning.records}
        plans = []
        for index, source in enumerate(records):
            resolved = self.manager.resolve(source)
            length = source.end_frame - source.start_frame + 1.0
            target_range = planning.next_available_range(resolved.generator, length=length)
            base = source.name + "_Copy"
            name = base
            suffix = 2
            while name in names:
                name = f"{base}{suffix}"
                suffix += 1
            names.add(name)
            plans.append((source, target_range, name))
            planning.records.append(
                clip_manager.ClipRecord(
                    record_id=f"__batch_duplicate_{index}",
                    name=name,
                    generator_uuid=source.generator_uuid,
                    action_style_uuid=source.action_style_uuid,
                    start_frame=target_range[0],
                    end_frame=target_range[1],
                )
            )
        return plans

    @QtCore.Slot()
    def mirror_selected_path(self):
        records = self.authoring_records()
        if not records:
            return
        axis = self.mirror_axis_combo.currentText()
        try:
            self._require_same_character_batch(records)
            if len(records) == 1:
                results = [path_authoring.mirror_clip_path(
                    self.manager, records[0].record_id, axis
                )]
            else:
                results = self._run_authoring_records(
                    "Mirror Path",
                    "MotionMaker Extended Mirror Paths",
                    records,
                    lambda record: path_authoring.mirror_clip_path(
                        self.manager, record.record_id, axis
                    ),
                )
            if len(results) == 1:
                result = results[0]
                print(
                    "[MOTION MAKER EXTENDED] Mirrored Path:",
                    records[0].name,
                    "| axis =",
                    result.axis,
                    "| range =",
                    (result.start, result.end),
                    "| keys =",
                    result.key_count,
                    "| channels =",
                    result.channels,
                )
            else:
                print(
                    "[MOTION MAKER EXTENDED] Mirrored Paths:",
                    len(results),
                    "| axis =",
                    axis,
                )
            self._restore_authoring_selection(
                {record.record_id for record in records}, self._primary_record_id
            )
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Mirror Path", exc)

    @QtCore.Slot()
    def delete_selected(self):
        records = self.authoring_records()
        if not records:
            return
        names = ", ".join(record.name for record in records[:5])
        if len(records) > 5:
            names += f", … ({len(records)} total)"
        question = (
            f'Delete Clip "{records[0].name}" and clean its associated '
            "animation, Path and Root Motion data?"
            if len(records) == 1
            else (
                f"Delete selected Clip(s) and clean their associated animation, "
                f"Path and Root Motion data?\n\n{names}"
            )
        )
        answer = QtWidgets.QMessageBox.question(
            self,
            "Delete Clip",
            question,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
            QtWidgets.QMessageBox.Cancel,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return
        try:
            self._require_same_character_batch(records)
            if len(records) == 1:
                results = [self._delete_one_clip(records[0])]
            else:
                results = self._run_authoring_records(
                    "Delete Clip",
                    "MotionMaker Extended Delete Clips",
                    records,
                    self._delete_one_clip,
                )
            for result in results:
                for warning in result.warnings:
                    cmds.warning("MotionMaker Extended Delete Clip: " + warning)
            self._authoring_selected_ids.clear()
            self._primary_record_id = ""
            self._selection_anchor_id = ""
            self.refresh()
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Delete Clip", exc)

    def _delete_one_clip(self, record):
        """The original single-Clip delete path, shared by single and batch UI."""

        return clip_delete.delete_clip(self.manager, record)

    def _create_batch_progress_dialog(self, operation_name, total):
        dialog = QtWidgets.QProgressDialog(self)
        dialog.setWindowTitle(operation_name)
        dialog.setRange(0, total)
        dialog.setValue(0)
        dialog.setCancelButton(None)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumDuration(250)
        # Keep the UI thread blocked by the operation. A modal progress dialog's
        # setValue() pumps the global event loop, which could admit unrelated
        # Maya edits into the open batch Undo chunk.
        dialog.setWindowModality(QtCore.Qt.NonModal)
        dialog.setMinimumWidth(320)
        return dialog

    def _run_authoring_records(
        self, operation_name, chunk_name, records, operation
    ):
        """Coordinate a batch while leaving every Clip decision to its service."""

        record_ids = tuple(record.record_id for record in records)
        if len(record_ids) == 1:
            return [operation(self.manager.get(record_ids[0]))]

        dialog = self._create_batch_progress_dialog(operation_name, len(record_ids))

        def progress(index, total, record):
            dialog.setLabelText(
                f"{operation_name}\n\nProcessing {index} / {total}\n{record.name}"
            )
            dialog.setValue(index - 1)
            dialog.repaint()

        try:
            results = authoring_batch.run_records(
                self.manager,
                chunk_name,
                record_ids,
                operation,
                on_progress=progress,
            )
            dialog.setValue(len(record_ids))
            return results
        finally:
            dialog.close()
            dialog.deleteLater()

    def focus_selected(self, focus_delay_ms=0):
        record = self.selected_record()
        if record is None:
            return
        try:
            self._begin_selection_guard()
            try:
                resolved = self.manager.resolve(record)
                self.stock_editor.ensure_character_context(resolved.character)
                frame_start, frame_end = self.manager.focus(
                    record,
                    include_context=not self._workspace_mode.is_root_motion,
                )
                target = self._activate_clip_spatial_context(
                    record, resolved, frame_start, frame_end
                )
                if target:
                    self._select_authoring_node_guarded(target)
            finally:
                # Maya may deliver SelectionChanged after cmds.select/the Qt
                # selection method returns. Keep both loaders blocked through a
                # brief safety window so selecting a Path (not a Character)
                # cannot temporarily clear the embedded Autodesk model.
                self._defer_selection_guard_release()
            self._update_clip_highlight()
            self._last_focused_record_id = record.record_id
            self._viewport_focus.request(focus_delay_ms)
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended could not focus Clip: {exc}")

    def _activate_clip_spatial_context(
        self, record, resolved, frame_start: float, frame_end: float
    ) -> str:
        """Apply the mode-specific trail/visibility route and return its target."""

        self.stock_editor.ensure_character_context(resolved.character)
        if self._workspace_mode.is_root_motion:
            path_authoring.hide_character_paths(resolved.character)
            motion_trails.set_extended_motion_trail_visibility(False)
            guide = root_guide.guide_for_character(resolved.character)
            root_guide.set_all_visibility(bool(guide), except_guide=guide)
            if guide:
                motion_trails.update_root_motion_trail(
                    guide,
                    frame_start,
                    frame_end,
                    visible=self.create_trail_checkbox.isChecked(),
                )
                return guide
            motion_trails.set_root_motion_trail_visibility(False)
            # An unextracted Character must not fall back to its hidden Path or
            # Generator. Preserve the user's current Maya selection.
            return ""

        root_guide.set_all_visibility(False)
        motion_trails.set_root_motion_trail_visibility(False)
        path = clip_manager.path_for_generator(resolved.generator)
        target = path or resolved.generator
        if path:
            path_authoring.show_only_path(path, resolved.character)
            motion_trails.create_path_motion_trail(path, frame_start, frame_end)
            motion_trails.set_extended_motion_trail_visibility(
                self.create_trail_checkbox.isChecked()
            )
        return target

    def _set_workspace_mode(self, desired):
        if self._shutdown:
            return
        try:
            self._workspace_mode.set_mode(desired)
        except Exception as exc:
            self.root_motion_mode_button.setChecked(
                self._workspace_mode.is_root_motion
            )
            self.animation_mode_button.setChecked(
                not self._workspace_mode.is_root_motion
            )
            self._show_error("Change Workspace Mode", exc)
            return
        if self.selected_record():
            self._last_focused_record_id = ""
            self.focus_selected(focus_delay_ms=0)
        self._update_clip_highlight()
        self._refresh_root_guide_ui()

    def select_authoring_node(self, target: str) -> bool:
        """Select one Path/Generator through the stable embedded-view route."""

        self._begin_selection_guard()
        try:
            return self._select_authoring_node_guarded(target)
        finally:
            self._defer_selection_guard_release()

    def activate_authoring_path(self, path: str, generator: str = "") -> bool:
        """Retarget the one trail, update visibility, then select the Path row."""

        character = ""
        if generator and cmds.objExists(generator):
            try:
                character = clip_manager.character_for_generator(generator)
            except Exception:
                character = ""
        path_authoring.show_only_path(path, character)
        motion_trails.create_path_motion_trail(
            path,
            cmds.playbackOptions(query=True, minTime=True),
            cmds.playbackOptions(query=True, maxTime=True),
        )
        motion_trails.set_extended_motion_trail_visibility(
            self.create_trail_checkbox.isChecked()
            and not self._workspace_mode.is_root_motion
        )
        return self.select_authoring_node(path)

    def _select_authoring_node_guarded(self, target: str) -> bool:
        # Prefer the stock view's own selection route: it highlights the Path row
        # and selects its Maya scene node while Autodesk's loader is blocked.
        self._last_hierarchy_selection_succeeded = multigenerator.select_scene_node(
            self.stock_editor.outliner_view,
            target,
        )
        if (
            not self._last_hierarchy_selection_succeeded
            and target
            and cmds.objExists(target)
        ):
            cmds.select(target, replace=True)
        return self._last_hierarchy_selection_succeeded

    def _begin_selection_guard(self):
        if self._selection_guard_prior is None:
            self._selection_guard_prior = (
                self.stock_editor.selection_callback_blocked,
                self.stock_editor._extended_selection_restore_blocked,
            )
        self.stock_editor.selection_callback_blocked = True
        self.stock_editor._extended_selection_restore_blocked = True

    def _defer_selection_guard_release(self):
        # Autodesk's OutlinerView.selectionChanged resets its own flag to False;
        # reassert it before returning to Maya's event loop.
        self.stock_editor.selection_callback_blocked = True
        self.stock_editor._extended_selection_restore_blocked = True
        if self._selection_guard_release_scheduled:
            return
        self._selection_guard_release_scheduled = True
        QtCore.QTimer.singleShot(
            multigenerator.SAFE_MOUSE_DEFER_MS,
            self._release_selection_guard,
        )

    @QtCore.Slot()
    def _release_selection_guard(self):
        prior = self._selection_guard_prior
        self._selection_guard_prior = None
        self._selection_guard_release_scheduled = False
        if prior is None or not isValid(self.stock_editor):
            return
        self.stock_editor.selection_callback_blocked = prior[0]
        self.stock_editor._extended_selection_restore_blocked = prior[1]

    def _refresh_pose_keys_ui(self):
        """Expose exact copy/paste ranges before invoking native MotionMaker."""

        record = self.selected_record()
        self._refresh_generate_selection_button(record)
        buttons = (
            self.copy_selection_button,
            self.copy_poses_button,
            self.smart_paste_button,
            self.paste_initial_pose_button,
        )
        if len(self.authoring_record_ids()) > 1:
            detail = "Clipboard actions require exactly one Authoring-selected Clip."
            self.clipboard_status_label.setText("Multiple")
            self.clipboard_status_label.setToolTip(detail)
            self.copy_poses_button.setText("Copy Poses")
            self.smart_paste_button.setText("Paste Pose")
            for button in buttons:
                button.setEnabled(False)
                button.setToolTip(detail)
            self.placement_combo.setEnabled(False)
            self.placement_combo.setToolTip(detail)
            return
        if record is None:
            self.clipboard_status_label.setText("—")
            self.clipboard_status_label.setToolTip("Select a valid Clip first.")
            self.copy_poses_button.setText("Copy Poses")
            self.smart_paste_button.setText("Paste Pose")
            for button in buttons:
                button.setEnabled(False)
                button.setToolTip("Select a valid Clip first.")
            self.placement_combo.setEnabled(False)
            return
        try:
            resolved = self.manager.resolve(record)
            timing = self.manager.timing(record)
            current = float(cmds.currentTime(query=True))
            status = pose_keys.clipboard_status(resolved.character)
            selection_plan = pose_keys.copy_selection_plan(current)
            copy_plan = pose_keys.smart_copy_plan(self.manager, record, current)
            paste_plan = pose_keys.smart_paste_plan(self.manager, record, current)
            inside = (
                timing.reserved_start - pose_keys.TIME_TOLERANCE
                <= current
                <= timing.reserved_end + pose_keys.TIME_TOLERANCE
            )
        except Exception as exc:
            self.clipboard_status_label.setText("Invalid")
            self.clipboard_status_label.setToolTip(str(exc))
            for button in buttons:
                button.setEnabled(False)
                button.setToolTip(str(exc))
            self.placement_combo.setEnabled(False)
            return

        status_label = status.label.removeprefix("Clipboard: ")
        self.placement_combo.setToolTip(self._placement_tooltip)
        self.clipboard_status_label.setText(status_label)
        self.clipboard_status_label.setToolTip(status.detail)
        self.copy_selection_button.setEnabled(selection_plan.enabled)
        self.copy_selection_button.setToolTip(selection_plan.detail)
        self.copy_poses_button.setText(copy_plan.label)
        self.copy_poses_button.setEnabled(copy_plan.enabled)
        self.copy_poses_button.setToolTip(copy_plan.detail)
        self.smart_paste_button.setText(paste_plan.label)
        self.smart_paste_button.setEnabled(paste_plan.enabled)
        placement_label = self.placement_combo.currentText()
        self.smart_paste_button.setToolTip(
            paste_plan.detail + f" Placement: {placement_label}."
        )
        self.placement_combo.setEnabled(status.compatible)
        self.paste_initial_pose_button.setEnabled(inside)
        source = pose_keys.initial_pose_source(resolved.character)
        self.paste_initial_pose_button.setToolTip(
            f"Key the {source} at current frame {_format_frame(current)}. "
            f"Hard-limited to Clip context {_format_frame(timing.reserved_start)}–"
            f"{_format_frame(timing.reserved_end)}; current time does not move."
        )
        self.delete_clip_keys_button.setToolTip(
            "Delete only MotionMaker Character joint-plug keys in each selected "
            "Clip's reserved range. Path animation is not affected."
        )

    def _refresh_generate_selection_button(self, record):
        enabled = False
        detail = "Select a valid Clip first."
        if record is not None:
            selected = pose_keys.time_slider_selection_range()
            if selected is None:
                detail = "Shift-select an explicit Time Slider range first."
            else:
                enabled = True
                detail = (
                    "Regenerate the selected Clip's Generator + Action Style at "
                    f"frames {_format_frame(selected[0])}–"
                    f"{_format_frame(selected[1])}. The explicit range is used "
                    "without Clip-boundary clamping; playback range and current "
                    "time remain unchanged."
                )
        self.generate_selection_button.setEnabled(enabled)
        self.generate_selection_button.setToolTip(detail)

    @QtCore.Slot()
    def copy_selection(self):
        record = self.selected_record()
        if record is None:
            return
        try:
            pose_keys.copy_selection(self.manager, record)
            self._refresh_pose_keys_ui()
        except Exception as exc:
            self._show_error("Copy Selection", exc)
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def copy_poses(self):
        record = self.selected_record()
        if record is None:
            return
        try:
            pose_keys.copy_poses(self.manager, record)
            self._refresh_pose_keys_ui()
        except Exception as exc:
            self._show_error("Copy Poses", exc)
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def smart_paste(self):
        record = self.selected_record()
        if record is None:
            return
        try:
            pose_keys.smart_paste(
                self.manager,
                record,
                placement=self.placement_combo.currentData(),
            )
            root_motion.mark_clip_stale(
                self.manager,
                record,
                reason="Character poses were pasted through MotionMaker Extended.",
            )
            self.refresh()
            self._restore_selection(record.record_id)
        except Exception as exc:
            self._show_error("Smart Paste", exc)
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def paste_initial_pose(self):
        record = self.selected_record()
        if record is None:
            return
        try:
            source = pose_keys.paste_initial_pose(self.manager, record)
            root_motion.mark_clip_stale(
                self.manager,
                record,
                reason="Initial Pose was keyed through MotionMaker Extended.",
            )
            print(
                "[MOTION MAKER EXTENDED] Initial Pose keyed:",
                record.name,
                "| frame =",
                cmds.currentTime(query=True),
                "| source =",
                source,
            )
            self.refresh()
            self._restore_selection(record.record_id)
        except Exception as exc:
            self._show_error("Paste Initial Pose", exc)
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def delete_clip_keys(self):
        records = self.authoring_records()
        if not records:
            return
        try:
            self._require_same_character_batch(records)
            self._require_valid_batch(records, "Clear Clip Keys")
            if len(records) == 1:
                results = [self._clear_one_clip(records[0])]
            else:
                results = self._run_authoring_records(
                    "Clear Clip Keys",
                    "MotionMaker Extended Clear Clip Keys Batch",
                    records,
                    self._clear_one_clip,
                )
            if len(results) == 1:
                result = results[0]
                print(
                    "[MOTION MAKER EXTENDED] Deleted Clip Character keys:",
                    records[0].name,
                    "| range =",
                    (result.start, result.end),
                    "| plugs =",
                    result.plug_count,
                    "| removed keys =",
                    result.removed_key_count,
                )
            else:
                print(
                    "[MOTION MAKER EXTENDED] Cleared Clip Character keys:",
                    len(results),
                    "Clip(s) | removed keys =",
                    sum(result.removed_key_count for result in results),
                )
            self.refresh()
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Clear Clip Keys", exc)
        self._viewport_focus.request(0)

    def _clear_one_clip(self, record):
        """The original single-Clip clear path, shared by single and batch UI."""

        result = pose_keys.delete_clip_keys(self.manager, record)
        root_motion.mark_clip_stale(
            self.manager,
            record,
            reason="Clip-context Character keys were deleted through MotionMaker Extended.",
        )
        return result

    @QtCore.Slot(bool)
    def _placement_changed(self, _index):
        QtCore.QSettings("MotionMakerExtended", "ClipManager").setValue(
            "poseKeysPlacement", self.placement_combo.currentData()
        )
        self.schedule_pose_keys_refresh()

    @QtCore.Slot()
    def generate_selected(self):
        record = self.selected_record()
        if record is None:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        try:
            # Intentionally no focus() here: generation must preserve the user's
            # playback range and current time exactly.
            self.manager.generate(record)
            try:
                root_motion.mark_clip_stale(self.manager, record)
            except Exception as exc:
                cmds.warning(
                    "MotionMaker Extended generated the Clip but could not persist "
                    f"its preparation-stale marker: {exc}"
                )
        except Exception as exc:
            self._show_error("(Re)Generate Clip", exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.refresh()
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def generate_selection(self):
        record = self.selected_record()
        selected = pose_keys.time_slider_selection_range()
        if record is None or selected is None:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        try:
            # Like whole-Clip generation, this operation never focuses or
            # reframes. Only its explicit sf/ef differ.
            self.manager.generate_selection(record, selected[0], selected[1])
            try:
                root_motion.mark_clip_stale(self.manager, record)
            except Exception as exc:
                cmds.warning(
                    "MotionMaker Extended generated the selection but could not "
                    f"persist its preparation-stale marker: {exc}"
                )
        except Exception as exc:
            self._show_error("(Re)Generate Selection", exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.refresh()
        self._viewport_focus.request(0)

    @QtCore.Slot()
    def extract_root_motion(self):
        """Populate/update the persistent Guide without touching canonical Bake."""

        records = self.authoring_records()
        if not records:
            return
        overwrite_ids = set()
        try:
            self._require_same_character_batch(records)
            self._require_valid_batch(records, "Extract Root Motion")
            for record in records:
                guide = root_guide.guide_for_record(record)
                if guide and root_guide.is_artist_modified(guide, record):
                    overwrite_ids.add(record.record_id)
            if overwrite_ids:
                names = ", ".join(
                    record.name for record in records if record.record_id in overwrite_ids
                )
                answer = QtWidgets.QMessageBox.question(
                    self,
                    "Re-extract Root Motion",
                    "These Root Motion Guide ranges contain manual curve edits:\n"
                    + names
                    + "\n\nRe-extracting will replace those Guide curves. Continue?",
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                    QtWidgets.QMessageBox.Cancel,
                )
                if answer != QtWidgets.QMessageBox.Yes:
                    return
        except Exception as exc:
            self._show_error("Extract Root Motion", exc)
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        try:
            def extract_one(record):
                return root_motion.extract_root_motion(
                    self.manager,
                    record,
                    overwrite_modified=record.record_id in overwrite_ids,
                )

            results = self._run_authoring_records(
                "Extract Root Motion",
                "MotionMaker Extended Extract Root Motion Batch",
                records,
                extract_one,
            )
            if len(results) == 1:
                result = results[0]
                self._root_motion_message = (
                    f'Extracted "{result.clip_name}" to editable Root Motion Guide '
                    f"({result.root_policy})."
                )
            else:
                self._root_motion_message = (
                    f"Extracted Root Motion for {len(results)} Clip(s)."
                )
            self.refresh()
            for result in results:
                print(
                    "[MOTION MAKER EXTENDED] Root Motion extracted:",
                    result.guide,
                    "| policy =",
                    result.root_policy,
                    "| auto markers =",
                    (result.jump_bout, result.jump_peak_frame),
                )
                for warning in result.warnings:
                    cmds.warning("MotionMaker Extended Root Motion: " + warning)
            if self._workspace_mode.is_root_motion:
                self._last_focused_record_id = ""
                self.focus_selected()
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Extract Root Motion", exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    @QtCore.Slot()
    def simplify_root_range(self):
        """Apply Maya's native simplifier to selected active-Guide keys."""

        record = self.selected_record()
        if record is None or not self._workspace_mode.is_root_motion:
            return
        try:
            result = root_guide.simplify_selected_range(self.manager, record)
            self._root_motion_message = (
                f'Simplified "{record.name}" Guide keys in '
                f"{_format_frame(result.start)}–{_format_frame(result.end)}."
            )
            self.refresh()
            self._restore_selection(record.record_id)
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended Simplify Range failed: {exc}")

    @QtCore.Slot()
    def bake_root_motion(self):
        """Consume the existing Guide and transactionally update canonical Bake."""

        records = self.authoring_records()
        if not records:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        try:
            self._require_same_character_batch(records)
            self._require_valid_batch(records, "Bake Root Motion")
            invalid = [
                record.name for record in records
                if root_guide.state(self.manager, record).state != root_guide.GUIDE_STATE_CURRENT
            ]
            if invalid:
                raise clip_manager.ClipManagerError(
                    "Every selected Clip needs a current Root Motion Guide before Bake: "
                    + ", ".join(invalid)
                )
            results = self._run_authoring_records(
                "Bake Root Motion",
                "MotionMaker Extended Bake Root Motion Batch",
                records,
                lambda record: root_motion.bake_root_motion(self.manager, record),
            )
            metrics = results[-1].validation
            if len(results) == 1:
                result = results[0]
                self._root_motion_message = (
                    f'Baked "{result.clip_name}" from Root Motion Guide — '
                    f"{metrics.joint_count} joints × {metrics.sample_count} frames — "
                    f"max pose error {metrics.max_pose_translation_error:.6g} units / "
                    f"{metrics.max_pose_orientation_error_degrees:.6g}°"
                )
            else:
                self._root_motion_message = (
                    f"Baked Root Motion for {len(results)} Clip(s); last validation: "
                    f"{metrics.joint_count} joints × {metrics.sample_count} frames."
                )
            self.refresh()
            for result in results:
                print(
                    "[MOTION MAKER EXTENDED] Root Motion Guide baked:",
                    result.export_root,
                    "| policy =",
                    result.root_policy,
                    "| pose translation error =",
                    result.validation.max_pose_translation_error,
                    "| pose orientation error degrees =",
                    result.validation.max_pose_orientation_error_degrees,
                    "| animation export set =",
                    result.animation_export_set,
                )
                for warning in result.warnings:
                    cmds.warning("MotionMaker Extended Root Motion: " + warning)
            if self._workspace_mode.is_root_motion:
                self._last_focused_record_id = ""
                self.focus_selected()
        except Exception as exc:
            self.manager.load()
            self.refresh()
            self._show_error("Bake Root Motion", exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    @QtCore.Slot()
    def prepare_root_motion(self):
        """Deprecated UI compatibility route; explicit new UI uses Extract/Bake."""

        self.extract_root_motion()
        record = self.selected_record()
        if record and root_guide.state(self.manager, record).state == root_guide.GUIDE_STATE_CURRENT:
            self.bake_root_motion()

    @QtCore.Slot()
    def prepare_reference_mesh(self):
        """Build the independent Character-level active-resolution reference asset."""

        character = self._current_character()
        if not character:
            self._show_error(
                "Prepare Reference Mesh",
                reference_mesh.ReferenceMeshError(
                    "Select a Clip or a MotionMaker Character-related scene node first."
                ),
            )
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        try:
            result = reference_mesh.prepare_character(character)
            metrics = result.validation
            reference_metrics = result.reference_validation
            self._root_motion_message = (
                f"Reference Mesh: {result.resolution_label} — "
                f"{len(result.prepared_meshes)} active / {result.inventory_mesh_count} inventory "
                f"mesh(es) — max weight error {metrics.max_absolute_weight_error:.3g}; "
                f"{metrics.deformation_joint_count} non-root deformation checks"
            )
            self.refresh()
            print(
                "[MOTION MAKER EXTENDED] Reference Skeletal Mesh prepared:",
                result.character,
                "| resolution =",
                result.resolution_label,
                "| source active meshes =",
                result.source_meshes,
                "| prepared meshes =",
                result.prepared_meshes,
                "| source inventory meshes =",
                result.inventory_mesh_count,
                "| influences =",
                metrics.influence_count,
                "| vertices =",
                metrics.vertex_count,
                "| max weight error =",
                metrics.max_absolute_weight_error,
                "| max normalization error =",
                metrics.max_normalization_error,
                "| deformation joints =",
                metrics.deformation_joint_count,
                "| production / skin / non-skin joints =",
                (
                    reference_metrics.production_joint_count,
                    reference_metrics.skin_influence_joint_count,
                    reference_metrics.non_influence_joint_count,
                ),
                "| max influence / non-influence reference error =",
                (
                    reference_metrics.max_influence_reference_matrix_error,
                    reference_metrics.max_non_influence_reference_matrix_error,
                ),
                "| max mesh / bindPre / geom matrix error =",
                (
                    reference_metrics.max_mesh_transform_error,
                    reference_metrics.max_bind_pre_matrix_error,
                    reference_metrics.max_geom_matrix_error,
                ),
                "| skeletal mesh export set =",
                result.skeletal_mesh_export_set,
            )
        except Exception as exc:
            self._show_error("Prepare Reference Mesh", exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _current_character(self):
        record = self.selected_record()
        if record is not None:
            try:
                return self.manager.resolve(record).character
            except Exception:
                pass
        for node in cmds.ls(selection=True, long=True) or []:
            character = multigenerator.owning_character_from_scene_node(node)
            if character:
                return character
        remembered = getattr(self.stock_editor, "_extended_last_character_node", "")
        if remembered and cmds.objExists(remembered):
            return remembered
        return ""

    @QtCore.Slot()
    def sync_selected(self):
        selected_id = self.selected_record_id()
        synced, failures = game_exporter.sync_selected(self.manager)
        self.refresh()
        self._restore_selection(selected_id)
        if failures:
            details = "\n".join(
                f"{record.name if record is not None else 'Cleanup'}: {exc}"
                for record, exc in failures
            )
            QtWidgets.QMessageBox.warning(
                self,
                "Sync Selected to Game Exporter",
                f"Synced {len(synced)} Clip(s).\n\nSkipped:\n{details}",
            )

    @QtCore.Slot()
    def open_game_exporter(self):
        try:
            game_exporter.open_game_exporter()
        except Exception as exc:
            self._show_error("Open Game Exporter", exc)

    def _item_changed(self, item):
        if self._refreshing:
            return
        record_id = self._record_id_for_row(item.row())
        if not record_id:
            # A queued Qt item signal may outlive a table rebuild. Never pass
            # that stale/empty identity into the scene-persistent service.
            return
        if item.column() == self.COL_EXPORT:
            try:
                self.manager.set_export_selected(
                    record_id,
                    item.checkState() == QtCore.Qt.Checked,
                )
            except Exception as exc:
                self._show_error("Change Export Selection", exc)
            # Do not rebuild the table inside the checkbox's physical mouse
            # event. QTableWidget emits cellClicked afterwards; deleting the
            # clicked item synchronously made that later signal report row -1
            # and an empty record id. Defer the status/header rebuild until the
            # current event has completed.
            self.schedule_refresh()
            return
        if item.column() not in (
            self.COL_NAME,
            self.COL_START,
            self.COL_END,
        ):
            return
        try:
            if item.column() == self.COL_NAME:
                self.manager.update(record_id, name=item.text())
            elif item.column() == self.COL_START:
                self.manager.update(record_id, start_frame=float(item.text()))
            else:
                self.manager.update(record_id, end_frame=float(item.text()))
        except Exception as exc:
            self._show_error("Edit Clip", exc)
        self.refresh()
        self._restore_selection(record_id)

    def _ordered_table_records(self):
        records = sorted(self.manager.records, key=lambda r: r.start_frame)
        if self._table_sort != "timeline":
            # Stable second pass keeps Start ascending for equal Names in both directions.
            records.sort(key=lambda r: r.name, reverse=self._table_sort == "name_desc")
        return records

    def _update_sort_indicator(self):
        header = self.table.horizontalHeader()
        header.setSortIndicator(self.COL_START if self._table_sort == "timeline" else self.COL_NAME,
                                QtCore.Qt.DescendingOrder if self._table_sort == "name_desc" else QtCore.Qt.AscendingOrder)
        header.setSortIndicatorShown(True)

    def _header_clicked(self, section):
        if self._refreshing:
            return
        if section == self.COL_NAME:
            viewport_anchor = self._capture_table_viewport()
            states = ("timeline", "name_asc", "name_desc")
            self._table_sort = states[(states.index(self._table_sort)+1) % len(states)]
            selected_ids = set(self._authoring_selected_ids)
            primary_id = self._primary_record_id
            ranks = {r.record_id: i for i, r in enumerate(self._ordered_table_records())}
            self._refreshing = True
            try:
                for row in range(self.table.rowCount()):
                    self.table.item(row, self.COL_NAME).sort_rank = ranks[self._record_id_for_row(row)]
                self.table.sortItems(self.COL_NAME, QtCore.Qt.AscendingOrder)
                self._update_sort_indicator()
                self._restore_authoring_selection(selected_ids, primary_id)
                self._restore_table_viewport(viewport_anchor)
            finally:
                self._refreshing = False
            return
        if section != self.COL_EXPORT:
            self._update_sort_indicator()
            return
        records = list(self.manager.records)
        all_selected = bool(records) and all(
            self.manager.is_export_selected(record) for record in records
        )
        self.manager.set_all_export_selected(not all_selected)
        self.refresh()

    def _update_export_header(self):
        item = self.table.horizontalHeaderItem(self.COL_EXPORT)
        if item is None:
            return
        records = list(self.manager.records)
        selected = sum(
            1 for record in records if self.manager.is_export_selected(record)
        )
        if not records or selected == 0:
            state = QtCore.Qt.Unchecked
        elif selected == len(records):
            state = QtCore.Qt.Checked
        else:
            state = QtCore.Qt.PartiallyChecked
        item.setCheckState(state)

    def _generator_changed(self, combo, _index):
        if self._refreshing:
            return
        record_id = combo.property("record_id")
        generator = clip_manager.resolve_uuid(
            combo.currentData(), clip_manager.GENERATOR_NODE_TYPE
        )
        if not generator:
            return
        actions = clip_manager.action_style_nodes(generator)
        try:
            if not actions:
                raise clip_manager.ClipManagerError(
                    "The selected Generator has no Action Style."
                )
            current = self.manager.get(record_id)
            action = clip_manager.resolve_uuid(
                current.action_style_uuid, clip_manager.ACTION_CONTROL_NODE_TYPE
            )
            if not action or clip_manager.action_style_index(generator, action) is None:
                action = actions[0][1]
            self.manager.update(record_id, generator=generator, action_style=action)
        except Exception as exc:
            self._show_error("Change Generator", exc)
        self.refresh()
        self._restore_selection(record_id)
        try:
            updated = self.manager.resolve(self.manager.get(record_id))
            path = clip_manager.path_for_generator(updated.generator)
            if path:
                path_authoring.show_only_path(path, updated.character)
                # Do not move Qt/model selection while the combo popup is
                # closing. The next row click/focus selects the live Path.
                motion_trails.create_path_motion_trail(
                    path,
                    cmds.playbackOptions(query=True, minTime=True),
                    cmds.playbackOptions(query=True, maxTime=True),
                )
                motion_trails.set_extended_motion_trail_visibility(
                    self.create_trail_checkbox.isChecked()
                    and not self._workspace_mode.is_root_motion
                )
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended could not activate Clip Path: {exc}")

    def _action_style_changed(self, combo, _index):
        if self._refreshing:
            return
        record_id = combo.property("record_id")
        action = clip_manager.resolve_uuid(
            combo.currentData(), clip_manager.ACTION_CONTROL_NODE_TYPE
        )
        if not action:
            return
        try:
            self.manager.update(record_id, action_style=action)
        except Exception as exc:
            self._show_error("Change Action Style", exc)
        self.refresh()
        self._restore_selection(record_id)

    def _selection_changed(self):
        if self._refreshing:
            return
        selected_ids = self._selected_row_ids()
        preferred = self._pending_primary_record_id or self._record_id_for_row(
            self.table.currentRow()
        )
        self._pending_primary_record_id = ""
        if preferred and preferred in selected_ids:
            self._primary_record_id = preferred
            self._selection_anchor_id = preferred
        elif self._primary_record_id not in selected_ids:
            self._primary_record_id = selected_ids[0] if selected_ids else ""
        self._authoring_selected_ids = set(selected_ids)
        self.table.setProperty("mmePrimaryRecordId", self._primary_record_id)
        self.table.viewport().update()
        record_id = self.selected_record_id()
        self._update_clip_highlight()
        self.rebuild_reference_action.setEnabled(bool(self._current_character()))
        self._refreshing = True
        try:
            self._refresh_rebase_start_checkbox()
        finally:
            self._refreshing = False
        self._refresh_pose_keys_ui()
        if not record_id:
            self._last_focused_record_id = ""
            return
        if record_id != self._last_focused_record_id:
            self.focus_selected(focus_delay_ms=self._table_focus_delay())

    def _before_authoring_mouse_press(self, row, column, _modifiers):
        if self._refreshing or column == self.COL_EXPORT:
            return
        record_id = self._record_id_for_row(row)
        if not record_id:
            return
        self._pending_primary_record_id = record_id
        if self._primary_record_id and (
            self._record_character_identity(record_id)
            != self._record_character_identity(self._primary_record_id)
        ):
            self._refreshing = True
            try:
                self.table.clearSelection()
                self.table.setCurrentIndex(QtCore.QModelIndex())
            finally:
                self._refreshing = False
            self._authoring_selected_ids.clear()
            self._primary_record_id = ""
            self._selection_anchor_id = ""

    def _record_character_identity(self, record_id):
        if not record_id:
            return ""
        try:
            from .character_export import character_identity
            return character_identity(self.manager.resolve(record_id).character)
        except Exception:
            return ""

    def _selected_row_ids(self):
        model = self.table.selectionModel()
        rows = sorted(index.row() for index in (model.selectedRows() if model else []))
        result = []
        for row in rows:
            record_id = self._record_id_for_row(row)
            if record_id:
                result.append(record_id)
        if len(result) > 1:
            preferred = self._pending_primary_record_id or self._primary_record_id or result[-1]
            character = self._record_character_identity(preferred)
            result = [
                record_id for record_id in result
                if self._record_character_identity(record_id) == character
            ]
            if len(result) != len(rows):
                self._restore_authoring_selection(result, preferred)
        return result

    def _require_valid_batch(self, records, operation):
        invalid = [record.name for record in records if self.manager.status(record) != "OK"]
        if invalid:
            raise clip_manager.ClipManagerError(
                operation + " requires every selected Clip to be valid: " + ", ".join(invalid)
            )

    def _require_same_character_batch(self, records):
        identities = {
            self._record_character_identity(record.record_id) for record in records
        }
        if "" in identities or len(identities) != 1:
            raise clip_manager.ClipManagerError(
                "Authoring batch selection must belong to one Character."
            )

    def _refresh_rebase_start_checkbox(self):
        """Project the temporary Authoring selection into a native tri-state."""

        record_ids = self.authoring_record_ids()
        values = [self.manager.rebase_start_root(record_id) for record_id in record_ids]
        if values and all(values):
            state = QtCore.Qt.CheckState.Checked
        elif any(values):
            state = QtCore.Qt.CheckState.PartiallyChecked
        else:
            state = QtCore.Qt.CheckState.Unchecked
        self._rebase_aggregate_state = state
        self.rebase_start_checkbox.setTristate(len(record_ids) > 1)
        self.rebase_start_checkbox.setCheckState(state)
        self.rebase_start_checkbox.setEnabled(bool(record_ids))

    @QtCore.Slot(bool)
    def _rebase_start_clicked(self, _checked=False):
        if self._refreshing:
            return
        record_ids = self.authoring_record_ids()
        primary_id = self.selected_record_id()
        if not record_ids or not primary_id:
            return
        enabled = self._rebase_aggregate_state != QtCore.Qt.CheckState.Checked
        try:
            if len(record_ids) == 1:
                self.manager.set_rebase_start_root(record_ids[0], enabled)
            else:
                authoring_batch.run_records(
                    self.manager,
                    "MotionMaker Extended Rebase Root at Clip Start Batch",
                    record_ids,
                    lambda record: self.manager.set_rebase_start_root(record, enabled),
                )
        except Exception as exc:
            self._show_error("Rebase Root at Clip Start", exc)
        self.refresh()
        self._restore_authoring_selection(record_ids, primary_id)

    def _cell_clicked(self, row, column):
        """Restore a stale/blank Character tree, then handle boundary clicks."""

        if self._refreshing:
            return
        # The export checkbox is synchronization metadata, not an authoring
        # selection. It must not select/restore a Path or return viewport focus.
        if column == self.COL_EXPORT:
            return
        record_id = self._record_id_for_row(row)
        if not record_id:
            return
        if record_id != self.selected_record_id():
            return
        try:
            record = self.manager.get(record_id)
            resolved = self.manager.resolve(record)
            timing = self.manager.timing(record)
            frame_start, frame_end = (
                (record.start_frame, record.end_frame)
                if self._workspace_mode.is_root_motion
                else (timing.reserved_start, timing.reserved_end)
            )
            target = self._activate_clip_spatial_context(
                record, resolved, frame_start, frame_end
            )
            if target:
                self.select_authoring_node(target)
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended could not restore Clip hierarchy: {exc}")
            return
        self._time_cell_clicked(row, column)
        if column not in (self.COL_PRE, self.COL_START, self.COL_END, self.COL_POST):
            self._viewport_focus.request(self._time_cell_focus_delay(column))

    def _time_cell_clicked(self, row, column):
        """Jump to one displayed boundary without changing playback framing."""

        if self._refreshing or column not in (
            self.COL_PRE,
            self.COL_START,
            self.COL_END,
            self.COL_POST,
        ):
            return
        try:
            record = self.manager.get(self._record_id_for_row(row))
            timing = self.manager.timing(record)
            frame = {
                self.COL_PRE: timing.reserved_start,
                self.COL_START: record.start_frame,
                self.COL_END: record.end_frame,
                self.COL_POST: timing.reserved_end,
            }[column]
            cmds.currentTime(frame, edit=True)
            self._viewport_focus.request(self._time_cell_focus_delay(column))
        except Exception as exc:
            cmds.warning(f"MotionMaker Extended could not jump to Clip frame: {exc}")

    def _table_focus_delay(self):
        return self._time_cell_focus_delay(self.table.currentColumn())

    def _time_cell_focus_delay(self, column):
        # Editable cells keep the whole platform double-click interval in which
        # a second click may legitimately start inline editing.
        if column in (self.COL_NAME, self.COL_START, self.COL_END):
            app = QtWidgets.QApplication.instance()
            return (app.doubleClickInterval() if app is not None else 400) + 25
        return 0

    @QtCore.Slot(bool)
    def _set_trail_visible(self, enabled):
        view = getattr(self.stock_editor, "outliner_view", None)
        if view is not None and isValid(view):
            view._motionmaker_extended_motion_trail_visible = bool(enabled)
        if self._workspace_mode.is_root_motion:
            motion_trails.set_extended_motion_trail_visibility(False)
            motion_trails.set_root_motion_trail_visibility(bool(enabled))
        else:
            motion_trails.set_extended_motion_trail_visibility(bool(enabled))
            motion_trails.set_root_motion_trail_visibility(False)

    def selected_record_id(self):
        live_ids = {record.record_id for record in self.manager.records}
        return self._primary_record_id if self._primary_record_id in live_ids else ""

    def authoring_record_ids(self):
        live_ids = {record.record_id for record in self.manager.records}
        return [
            record.record_id for record in self._ordered_table_records()
            if record.record_id in self._authoring_selected_ids
            and record.record_id in live_ids
        ]

    def authoring_records(self):
        return [self.manager.get(record_id) for record_id in self.authoring_record_ids()]

    def selected_record(self):
        record_id = self.selected_record_id()
        if not record_id:
            return None
        try:
            return self.manager.get(record_id)
        except clip_manager.ClipManagerError:
            return None

    def _record_id_for_row(self, row):
        item = self.table.item(row, self.COL_NAME)
        return item.data(QtCore.Qt.UserRole) if item else ""

    def _restore_selection(self, record_id):
        if record_id and record_id in self._authoring_selected_ids:
            record_ids = set(self._authoring_selected_ids)
        else:
            record_ids = {record_id} if record_id else set()
        self._restore_authoring_selection(record_ids, record_id)

    def _restore_authoring_selection(self, record_ids, primary_id=""):
        live_ids = {record.record_id for record in self.manager.records}
        record_ids = set(record_ids) & live_ids
        if primary_id not in record_ids:
            primary_id = next(
                (record.record_id for record in self._ordered_table_records()
                 if record.record_id in record_ids),
                "",
            )
        self._authoring_selected_ids = set(record_ids)
        self._primary_record_id = primary_id
        if self._selection_anchor_id not in record_ids:
            self._selection_anchor_id = primary_id
        self.table.setProperty("mmePrimaryRecordId", primary_id)
        selection = self.table.selectionModel()
        prior_refreshing = self._refreshing
        self._refreshing = True
        try:
            self.table.clearSelection()
            primary_index = QtCore.QModelIndex()
            for row in range(self.table.rowCount()):
                if self._record_id_for_row(row) not in record_ids:
                    continue
                index = self.table.model().index(row, self.COL_NAME)
                selection.select(
                    index,
                    QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows,
                )
                if self._record_id_for_row(row) == primary_id:
                    primary_index = index
            if primary_index.isValid():
                selection.setCurrentIndex(primary_index, QtCore.QItemSelectionModel.NoUpdate)
        finally:
            self._refreshing = prior_refreshing
        self.table.viewport().update()
        if not prior_refreshing:
            self._selection_changed()

    def _next_clip_name(self):
        return clip_manager.next_clip_name(self.manager.records)

    def _show_error(self, title, exc):
        cmds.warning(f"MotionMaker Extended {title} failed: {exc}")
        QtWidgets.QMessageBox.warning(self, title, str(exc))

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        dialog = getattr(self, "_timeline_dialog", None)
        if dialog is not None and isValid(dialog):
            dialog.reject()
        if hasattr(self, "_pose_status_timer"):
            self._pose_status_timer.stop()
        self._clip_highlight.shutdown()
        self._workspace_mode.shutdown()
        self._viewport_focus.shutdown()
        self._release_selection_guard()
        for callback in self._scene_callbacks:
            try:
                om.MMessage.removeCallback(callback)
            except Exception:
                pass
        self._scene_callbacks = []
        view = getattr(self.stock_editor, "outliner_view", None)
        if view is not None and isValid(view):
            if getattr(view, "_motionmaker_extended_clip_manager", None) is self.manager:
                delattr(view, "_motionmaker_extended_clip_manager")
            if getattr(view, "_motionmaker_extended_clip_widget", None) is self:
                delattr(view, "_motionmaker_extended_clip_widget")
            if hasattr(view, "_motionmaker_extended_motion_trail_visible"):
                delattr(view, "_motionmaker_extended_motion_trail_visible")

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)


def _format_frame(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:g}"


def _format_fps(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:.3f}"


def _clip_before_scene_change(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget._clip_highlight.clear()


def _clip_scene_reloaded(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget.schedule_refresh(reload_records=True)


def _clip_scene_structure_changed(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget.schedule_refresh(reload_records=False)


def _clip_name_changed(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget.schedule_refresh(reload_records=False)


def _clip_time_unit_changed(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget.schedule_refresh(reload_records=False)


def _clip_time_changed(*args):
    widget = args[-1] if args else None
    if widget is not None and isValid(widget):
        widget.schedule_pose_keys_refresh()
