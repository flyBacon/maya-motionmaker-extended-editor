"""Real Qt toolbar placement, inline rename, proposal CRUD and table refresh."""
from PySide6 import QtCore,QtWidgets,QtGui
app=QtWidgets.QApplication([])
from timeline_fixture import *
from motionmaker_extended import timeline_ui as ui
from motionmaker_extended.editor import _EmbeddedMOMAWindow
from motionmaker_extended.clip_ui import ClipManagerWidget

cmds.select(c,replace=True)
stock=_EmbeddedMOMAWindow(parent=None)
widget=ClipManagerWidget(stock)
widget.show();app.processEvents()
# The management action is in the first MODE row directly before the trail checkbox.
def containing(layout, target):
    for i in range(layout.count()):
        item=layout.itemAt(i)
        if item.widget() is target: return layout,i
        if item.layout():
            found=containing(item.layout(),target)
            if found: return found
mode=widget._action_row_layouts[0]
index=mode.indexOf(widget.timeline_button)
assert index>=0
assert mode.itemAt(index+1).widget() is widget.create_trail_checkbox
assert widget._action_row_layouts[1].indexOf(widget.timeline_button)==-1

m=widget.manager
widget._restore_selection(ids[1])
dialog=ui.TimelineManagerDialog(m,on_applied=widget.refresh,parent=widget,generator_provider=lambda:g,duration=100)
dialog.show();app.processEvents()
canvas=dialog.canvas
buttons=[b.text() for b in dialog.findChildren(QtWidgets.QPushButton)]
assert 'Fit All' in buttons and 'Compact All' in buttons and 'Compact Selected' in buttons
assert all(name not in buttons for name in ('Fit Selected','+','−','-'))
assert 'Add Clip' in buttons and 'Delete Clip' in buttons and dialog.duration_spin.value()==100
canvas.selected.clear();canvas.fit();app.processEvents()
assert len(canvas._reserved_rects)==3
assert all(canvas._reserved_rects[k].left()<r.left() and canvas._reserved_rects[k].right()>r.right() for k,r in canvas._rects.items())

payload=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
original=canvas.plan.original[ids[1]]
def event(kind,key=None,point=None,mods=QtCore.Qt.NoModifier):
    point=point or canvas._rects[key].center().toPoint()
    e=QtGui.QMouseEvent(kind,QtCore.QPointF(point),QtCore.QPointF(canvas.viewport().mapToGlobal(point)),QtCore.Qt.LeftButton,QtCore.Qt.LeftButton,mods)
    app.sendEvent(canvas.viewport(),e)
event(QtCore.QEvent.MouseButtonDblClick,ids[1]);app.processEvents()
assert canvas.rename_editor is not None
canvas.rename_editor.setText('Renamed inline')
app.sendEvent(canvas.rename_editor,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_Return,QtCore.Qt.NoModifier))
assert canvas.rename_editor is None
assert canvas.plan.clips[ids[1]].name=='Renamed inline'
assert canvas.plan.original[ids[1]]==original
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==payload
canvas.begin_rename(ids[1]);canvas.rename_editor.setText('Discard')
app.sendEvent(canvas.rename_editor,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_Escape,QtCore.Qt.NoModifier))
assert canvas.plan.clips[ids[1]].name=='Renamed inline'
canvas.begin_rename(ids[1]);canvas.rename_editor.setText('Blur commit')
app.sendEvent(canvas.rename_editor,QtGui.QFocusEvent(QtCore.QEvent.FocusOut))
assert canvas.plan.clips[ids[1]].name=='Blur commit'
canvas.selected={ids[1]}
old_pixels=canvas.pixels
app.sendEvent(canvas,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_F,QtCore.Qt.NoModifier))
assert old_pixels<=canvas.pixels<=4.0

# Add and Delete are preview-only, including multi-delete and fresh records.
dialog.duration_spin.setValue(37);dialog.add_clip()
new=canvas.plan.added[0]
assert new.end-new.start+1==37 and new.name=='Clip'
assert len(m.records)==3
canvas.selected={new.record_id,ids[2]};dialog.delete_clips()
assert not canvas.plan.added and [c.record_id for c in canvas.plan.deleted]==[ids[2]]
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==payload
dialog.reset();assert not canvas.plan.dirty and len(canvas.plan.clips)==3

# Selected and dirty visual states coexist. Captured output is visually inspected.
canvas.plan.move([ids[1]],180)
assert canvas.plan.clips[ids[1]]!=canvas.plan.original[ids[1]]
canvas.plan.move([ids[1]],-180)
assert canvas.plan.clips[ids[1]]==canvas.plan.original[ids[1]]
canvas.plan.move([ids[1]],180);canvas.selected={ids[1]}
canvas.fit();dialog._changed();app.processEvents()
dialog.grab().save('/tmp/mme_timeline_refined.png')
dialog.reset()
# Force review is explicit, cancellable, and remains one Undo after table refresh.
# Auto interpolation warning must not introduce another modal confirmation.
cmds.keyTangent(guide,edit=True,inTangentType="auto",outTangentType="auto")
canvas.plan.move([ids[1]],180)
cmds.setKeyframe(p,attribute='translateY',time=270,value=123,inTangentType='linear',outTangentType='linear')
def force_review(accept):
    review=app.activeModalWidget()
    box=review.findChild(QtWidgets.QDialogButtonBox)
    assert box.button(QtWidgets.QDialogButtonBox.Apply).text()=='Clear Conflicts & Apply'
    box.button(QtWidgets.QDialogButtonBox.Apply if accept else QtWidgets.QDialogButtonBox.Cancel).click()
QtCore.QTimer.singleShot(50,lambda:force_review(False))
dialog.apply_layout()
assert m.get(ids[1]).start_frame==85
assert 270 in cmds.keyframe(p+'.translateY',query=True,timeChange=True)
QtCore.QTimer.singleShot(50,lambda:force_review(True))
dialog.apply_layout();app.processEvents()
assert m.get(ids[1]).start_frame==265
assert 'Managed key values are preserved' in dialog.last_apply_report
assert 270 not in cmds.keyframe(p+'.translateY',query=True,timeChange=True)
assert cmds.undoInfo(query=True,undoName=True)==tr.CHUNK
cmds.undo();m.load();widget.refresh()
assert m.get(ids[1]).start_frame==85
assert 270 in cmds.keyframe(p+'.translateY',query=True,timeChange=True)
cmds.cutKey(p,attribute='translateY',time=(270,270),clear=True)
dialog.reset();dialog.show();app.processEvents()
canvas.plan.rename(ids[1],'Table synced')
# Drive only our review dialog, not Autodesk hierarchy widgets.
def accept_review():
    review=app.activeModalWidget()
    box=review.findChild(QtWidgets.QDialogButtonBox)
    box.button(QtWidgets.QDialogButtonBox.Apply).click()
QtCore.QTimer.singleShot(50,accept_review)
dialog.apply_layout();app.processEvents()
assert m.get(ids[1]).name=='Table synced'
row=next(i for i in range(widget.table.rowCount()) if widget._record_id_for_row(i)==ids[1])
assert widget.table.item(row,widget.COL_NAME).text()=='Table synced'
assert ge.sync_status(m,m.get(ids[1]))=='Out of Sync'
cmds.undo();m.load();widget.refresh()
assert m.get(ids[1]).name=='B'
widget.shutdown();stock.close()
print('TIMELINE REFINEMENT UI: entry placement, toolbar, extents, dirty/selection, rename Enter/Escape/blur, F, Add/Delete/Duration, Apply/table/exporter and Undo passed',flush=True)
cmds.quit(force=True)
