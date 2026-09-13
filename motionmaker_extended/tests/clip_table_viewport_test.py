"""Animation Clips rebuilds preserve a record/pixel viewport anchor."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtWidgets

app = QtWidgets.QApplication([])

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

from motionmaker_extended import clip_delete, clip_manager
from motionmaker_extended.clip_ui import ClipManagerWidget


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="table_viewport", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
manager = clip_manager.ClipManager()
records = [
    manager.add(
        f"Clip {index:02d}",
        generator,
        action,
        25 + index * 49,
        25 + index * 49,
    )
    for index in range(48)
]


class FakeView:
    def get_generator_node(self):
        return generator


class FakeStock:
    def __init__(self):
        self.outliner_view = FakeView()
        self.selection_callback_blocked = False
        self._extended_selection_restore_blocked = False


widget = ClipManagerWidget(FakeStock())
widget.focus_selected = lambda *args, **kwargs: None
widget.resize(max(widget.minimumWidth(), 1200), 640)
widget.show()
app.processEvents()
bar = widget.table.verticalScrollBar()
assert bar.maximum() > 0
bar.setValue(int(bar.maximum() * 0.78))
app.processEvents()


def anchor():
    value = widget._capture_table_viewport()
    assert value["record_id"]
    return value


def assert_same_view(before, tolerance=2):
    after = anchor()
    assert after["record_id"] == before["record_id"]
    assert abs(after["offset"] - before["offset"]) <= tolerance
    assert widget.table.verticalScrollBar().value() > 0


visible = anchor()
anchor_index = visible["row_ids"].index(visible["record_id"])
selected_ids = {
    visible["row_ids"][min(anchor_index + 3, len(visible["row_ids"]) - 1)],
    visible["row_ids"][min(anchor_index + 5, len(visible["row_ids"]) - 1)],
}
primary_id = visible["row_ids"][min(anchor_index + 5, len(visible["row_ids"]) - 1)]
widget._restore_authoring_selection(selected_ids, primary_id)

# Ordinary operation refresh: record selection and viewport both survive.
widget.refresh()
app.processEvents()
assert_same_view(visible)
assert widget._authoring_selected_ids == selected_ids
assert widget._primary_record_id == primary_id

# Name sorting moves row indices but restores the same logical top record.
before_sort = anchor()
widget._header_clicked(widget.COL_NAME)
app.processEvents()
assert widget._table_sort == "name_asc"
assert_same_view(before_sort)
widget.refresh()
app.processEvents()
assert_same_view(before_sort)

# The actual UI Duplicate callback adds a row, refreshes, selects the new Clip,
# and still leaves the prior visual viewport anchored.
widget._restore_authoring_selection({primary_id}, primary_id)
before_add = anchor()
row_count = widget.table.rowCount()
widget.duplicate_selected()
app.processEvents()
assert_same_view(before_add)
assert widget.table.rowCount() == row_count + 1
added = widget.selected_record()
assert added and added.name.endswith("_Copy")
widget._restore_authoring_selection(selected_ids, primary_id)

# If the logical top row itself is deleted, the following surviving row from
# the old visual order becomes the replacement anchor instead of row zero.
before_delete = anchor()
old_ids = before_delete["row_ids"]
old_index = old_ids.index(before_delete["record_id"])
expected_next = next(
    record_id
    for record_id in old_ids[old_index + 1 :]
    if record_id != added.record_id
)
clip_delete.delete_clip(widget.manager, before_delete["record_id"])
widget.refresh()
app.processEvents()
after_delete = anchor()
assert after_delete["record_id"] == expected_next
assert abs(after_delete["offset"] - before_delete["offset"]) <= 2
assert widget.table.verticalScrollBar().value() > 0
assert widget._authoring_selected_ids == selected_ids
assert widget._primary_record_id == primary_id

print(
    "PASS record/pixel viewport anchor across refresh, sorting, row add and "
    "deleted-anchor nearest-survivor fallback; selection identity preserved",
    flush=True,
)
widget.shutdown()
cmds.quit(force=True)
