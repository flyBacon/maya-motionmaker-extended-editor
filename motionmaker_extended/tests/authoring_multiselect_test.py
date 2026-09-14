"""Offscreen table selection identity, Character isolation and export independence."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtCore, QtWidgets

app = QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

from motionmaker_extended import clip_manager
from motionmaker_extended.clip_ui import ClipManagerWidget


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")


def make_character(namespace):
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    cmds.motionMaker(generator, addPathLocator=True)
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    return character, generator, action


_c1, g1, a1 = make_character("authoring_select_a")
_c2, g2, a2 = make_character("authoring_select_b")
g1_alt = cmds.motionMaker(_c1, addGenerator=True)[0]
cmds.motionMaker(g1_alt, addPathLocator=True)
a1_alt = cmds.motionMaker(g1_alt, addActionStyle="basic_wolf")[0]
manager = clip_manager.ClipManager()
records = [
    manager.add("C", g1_alt, a1_alt, 3751, 3845),
    manager.add("A", g1, a1, 561, 660),
    manager.add("B", g1, a1, 3001, 3135),
    manager.add("Other", g2, a2, 561, 660),
]


class FakeView:
    def get_generator_node(self):
        return g1


class FakeStock:
    def __init__(self):
        self.outliner_view = FakeView()
        self.selection_callback_blocked = False
        self._extended_selection_restore_blocked = False


widget = ClipManagerWidget(FakeStock())
widget.focus_selected = lambda *args, **kwargs: None
assert widget.table.selectionMode() == QtWidgets.QAbstractItemView.ExtendedSelection
delegate = widget.table.itemDelegate()
assert delegate.PRIMARY != delegate.SECONDARY


def row_for(record_id):
    return next(
        row for row in range(widget.table.rowCount())
        if widget._record_id_for_row(row) == record_id
    )


def select(record_ids, primary):
    widget._restore_authoring_selection(set(record_ids), primary)
    app.processEvents()


a, b, c, other = records[1], records[2], records[0], records[3]

# Rebase is a native tri-state projection of temporary Authoring selection.
select([a.record_id, b.record_id], b.record_id)
assert widget.rebase_start_checkbox.isTristate()
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.Unchecked
)

widget.manager.set_rebase_start_root(a, True)
widget.refresh()
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.PartiallyChecked
)
widget.manager.set_rebase_start_root(b, True)
widget.refresh()
assert widget.rebase_start_checkbox.checkState() == QtCore.Qt.CheckState.Checked

# Mixed/unchecked click means all On; checked click means all Off. The batch is
# one Undo item and a later setter failure restores the earlier record write.
widget.manager.set_rebase_start_root(b, False)
widget.refresh()
cmds.flushUndo()
widget.rebase_start_checkbox.click()
assert all(widget.manager.rebase_start_root(record) for record in (a, b))
assert widget.rebase_start_checkbox.checkState() == QtCore.Qt.CheckState.Checked
assert cmds.undoInfo(query=True, undoName=True) == (
    "MotionMaker Extended Rebase Root at Clip Start Batch"
)
cmds.undo()
widget.manager.load()
widget.refresh()
assert widget.manager.rebase_start_root(a)
assert not widget.manager.rebase_start_root(b)
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.PartiallyChecked
)
cmds.redo()
widget.manager.load()
widget.refresh()
assert all(widget.manager.rebase_start_root(record) for record in (a, b))

cmds.flushUndo()
widget.rebase_start_checkbox.click()
assert not any(widget.manager.rebase_start_root(record) for record in (a, b))
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.Unchecked
)

cmds.flushUndo()
original_set_rebase = widget.manager.set_rebase_start_root
errors = []


def fail_second_rebase(record, enabled):
    if record.record_id == b.record_id:
        raise RuntimeError("injected Rebase failure")
    return original_set_rebase(record, enabled)


widget.manager.set_rebase_start_root = fail_second_rebase
original_show_error = widget._show_error
widget._show_error = lambda title, error: errors.append((title, str(error)))
widget.rebase_start_checkbox.click()
widget.manager.set_rebase_start_root = original_set_rebase
widget._show_error = original_show_error
assert errors and "injected Rebase failure" in errors[0][1]
assert not any(widget.manager.rebase_start_root(record) for record in (a, b))
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.Unchecked
)

# Single selection retains the old two-state setter and Undo behavior.
select([a.record_id], a.record_id)
assert not widget.rebase_start_checkbox.isTristate()
assert (
    widget.rebase_start_checkbox.checkState()
    == QtCore.Qt.CheckState.Unchecked
)
cmds.flushUndo()
widget.rebase_start_checkbox.click()
assert widget.manager.rebase_start_root(a)
assert widget.rebase_start_checkbox.checkState() == QtCore.Qt.CheckState.Checked
cmds.undo()
widget.manager.load()
widget.refresh()
assert not widget.manager.rebase_start_root(a)

# Normal single selection and an explicit additive selection use record ids.
select([a.record_id], a.record_id)
assert widget.authoring_record_ids() == [a.record_id]
assert widget.selected_record_id() == a.record_id

model = widget.table.selectionModel()
widget._pending_primary_record_id = b.record_id
model.select(
    widget.table.model().index(row_for(b.record_id), widget.COL_NAME),
    QtCore.QItemSelectionModel.Toggle | QtCore.QItemSelectionModel.Rows,
)
app.processEvents()
assert set(widget.authoring_record_ids()) == {a.record_id, b.record_id}
assert widget.selected_record_id() == b.record_id

# Toggle again removes B and keeps the remaining selected Clip primary.
widget._pending_primary_record_id = b.record_id
model.select(
    widget.table.model().index(row_for(b.record_id), widget.COL_NAME),
    QtCore.QItemSelectionModel.Toggle | QtCore.QItemSelectionModel.Rows,
)
app.processEvents()
assert widget.authoring_record_ids() == [a.record_id]
assert widget.selected_record_id() == a.record_id

# Shift's contiguous QItemSelection route selects A..C and makes the clicked end primary.
first = widget.table.model().index(row_for(a.record_id), widget.COL_NAME)
last = widget.table.model().index(row_for(c.record_id), widget.COL_NAME)
widget._pending_primary_record_id = c.record_id
model.select(
    QtCore.QItemSelection(first, last),
    QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows,
)
app.processEvents()
assert set(widget.authoring_record_ids()) == {a.record_id, b.record_id, c.record_id}
assert widget.selected_record_id() == c.record_id
assert widget.table.property("mmePrimaryRecordId") == c.record_id
assert widget.extract_root_button.isEnabled()
assert not widget.bake_root_button.isEnabled()  # one missing Guide disables the whole batch

# The coordinator re-fetches each record id and the operation resolves that
# record's own far-away range and Generator. Progress reports the same order.
class FakeProgressDialog:
    def __init__(self):
        self.labels = []
        self.values = []
        self.closed = False

    def setLabelText(self, value):
        self.labels.append(value)

    def setValue(self, value):
        self.values.append(value)

    def repaint(self):
        pass

    def close(self):
        self.closed = True

    def deleteLater(self):
        pass


progress_dialog = FakeProgressDialog()
original_progress_factory = widget._create_batch_progress_dialog
widget._create_batch_progress_dialog = lambda _name, _total: progress_dialog
contexts = []
results = widget._run_authoring_records(
    "Context Probe",
    "MotionMaker Extended Context Probe",
    [a, c],
    lambda record: contexts.append(
        (
            record.record_id,
            widget.manager.resolve(record).generator,
            record.start_frame,
            record.end_frame,
        )
    ),
)
assert results == [None, None]
assert contexts == [
    (a.record_id, g1, 561.0, 660.0),
    (c.record_id, g1_alt, 3751.0, 3845.0),
]
assert "Processing 1 / 2\nA" in progress_dialog.labels[0]
assert "Processing 2 / 2\nC" in progress_dialog.labels[1]
assert progress_dialog.values == [0, 1, 2]
assert progress_dialog.closed
widget._create_batch_progress_dialog = original_progress_factory

# A physical press on another Character clears the old Character before Qt selects it.
other_row = row_for(other.record_id)
widget._before_authoring_mouse_press(other_row, widget.COL_NAME, QtCore.Qt.NoModifier)
model.select(
    widget.table.model().index(other_row, widget.COL_NAME),
    QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows,
)
app.processEvents()
assert widget.authoring_record_ids() == [other.record_id]
assert widget.selected_record_id() == other.record_id

# Refresh/name sorting preserve the same selection identities and primary.
select([a.record_id, c.record_id], c.record_id)
widget._header_clicked(widget.COL_NAME)
widget.refresh()
assert set(widget.authoring_record_ids()) == {a.record_id, c.record_id}
assert widget.selected_record_id() == c.record_id

# Single-only commands continue to route exclusively through the primary Clip.
generated = []
generated_selection = []
copied = []
original_generate = widget.manager.generate
original_generate_selection = widget.manager.generate_selection
from motionmaker_extended import pose_keys
original_copy_poses = pose_keys.copy_poses
widget.manager.generate = lambda record: generated.append(record.record_id)
widget.manager.generate_selection = (
    lambda record, start, end: generated_selection.append((record.record_id, start, end))
)
pose_keys.copy_poses = lambda _manager, record: copied.append(record.record_id)
widget.generate_selected()
pose_keys.copy_poses(widget.manager, widget.selected_record())
cmds.playbackOptions(
    selectionVisible=True, selectionStartTime=3752, selectionEndTime=3756
)
widget.generate_selection()
assert generated == [c.record_id]
assert copied == [c.record_id]
assert generated_selection == [(c.record_id, 3752.0, 3756.0)]
widget.manager.generate = original_generate
widget.manager.generate_selection = original_generate_selection
pose_keys.copy_poses = original_copy_poses

# Clipboard controls use only Authoring row count. A second row disables the
# entire single-Clip row; returning to one restores the original dynamic rules.
from types import SimpleNamespace

original_clipboard_status = pose_keys.clipboard_status
original_copy_selection_plan = pose_keys.copy_selection_plan
original_smart_copy_plan = pose_keys.smart_copy_plan
original_smart_paste_plan = pose_keys.smart_paste_plan
original_initial_pose_source = pose_keys.initial_pose_source
pose_keys.clipboard_status = lambda _character: SimpleNamespace(
    label="Clipboard: Ready", detail="ready", compatible=True
)
pose_keys.copy_selection_plan = lambda _current: SimpleNamespace(
    enabled=True, detail="selection ready"
)
pose_keys.smart_copy_plan = lambda _manager, _record, _current: SimpleNamespace(
    label="Copy Poses 1–2", enabled=True, detail="copy ready"
)
pose_keys.smart_paste_plan = lambda _manager, _record, _current: SimpleNamespace(
    label="Paste 2 Poses", enabled=True, detail="paste ready"
)
pose_keys.initial_pose_source = lambda _character: "Visualization"
cmds.currentTime(a.start_frame)
select([a.record_id], a.record_id)
widget._refresh_pose_keys_ui()
clipboard_controls = (
    widget.copy_selection_button,
    widget.copy_poses_button,
    widget.smart_paste_button,
    widget.paste_initial_pose_button,
)
assert all(control.isEnabled() for control in clipboard_controls)
assert widget.placement_combo.isEnabled()

select([a.record_id, b.record_id], b.record_id)
widget._refresh_pose_keys_ui()
assert not any(control.isEnabled() for control in clipboard_controls)
assert not widget.placement_combo.isEnabled()

# Persistent Export membership neither enables nor disables Clipboard actions.
widget.manager.set_export_selected(a.record_id, True)
widget.manager.set_export_selected(b.record_id, True)
widget._refresh_pose_keys_ui()
assert not any(control.isEnabled() for control in clipboard_controls)
assert not widget.placement_combo.isEnabled()

select([a.record_id], a.record_id)
widget._refresh_pose_keys_ui()
assert all(control.isEnabled() for control in clipboard_controls)
assert widget.placement_combo.isEnabled()
assert "Stock MotionMaker Placement" in widget.placement_combo.toolTip()
pose_keys.clipboard_status = original_clipboard_status
pose_keys.copy_selection_plan = original_copy_selection_plan
pose_keys.smart_copy_plan = original_smart_copy_plan
pose_keys.smart_paste_plan = original_smart_paste_plan
pose_keys.initial_pose_source = original_initial_pose_source

# Export checkbox state is persistent metadata and does not alter row selection.
selected_before = set(widget.authoring_record_ids())
primary_before = widget.selected_record_id()
export_row = row_for(b.record_id)
export_item = widget.table.item(export_row, widget.COL_EXPORT)
assert not (export_item.flags() & QtCore.Qt.ItemIsSelectable)
export_item.setCheckState(QtCore.Qt.Unchecked)
app.processEvents()
assert not widget.manager.is_export_selected(b.record_id)
assert set(widget.authoring_record_ids()) == selected_before
assert widget.selected_record_id() == primary_before

widget.shutdown()
print(
    "PASS single/toggle/range selection, primary identity, Character isolation, "
    "sort/refresh persistence and independent export checkbox",
    flush=True,
)
cmds.quit(force=True)
