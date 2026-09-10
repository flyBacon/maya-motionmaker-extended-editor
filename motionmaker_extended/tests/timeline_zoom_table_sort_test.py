"""Real Qt zoom bounds and presentation-only record-stable table ordering."""
from PySide6 import QtCore,QtWidgets,QtGui
app=QtWidgets.QApplication([])
from timeline_fixture import *
from motionmaker_extended import timeline_ui as ui
from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.editor import _EmbeddedMOMAWindow
# Metadata deliberately stored out of timeline order; matching names have distinct starts/status.
m.update(ids[0],name='Zulu');m.update(ids[1],name='Alpha');m.update(ids[2],name='Alpha')
m.set_export_selected(ids[2],False)
m.records=[m.get(ids[2]),m.get(ids[0]),m.get(ids[1])];m.save()
stock=_EmbeddedMOMAWindow(parent=None)
widget=ClipManagerWidget(stock);widget.show();app.processEvents()
def order(): return [widget._record_id_for_row(i) for i in range(widget.table.rowCount())]
assert order()==ids
widget._restore_selection(ids[1]);app.processEvents()
cmds.select(joints[0],replace=True);app.processEvents()
# Capture actual row objects too: sorting must move widgets/status with their record.
def rows():
    return {widget._record_id_for_row(i):(
        widget.table.item(i,widget.COL_EXPORT).checkState(),
        widget.table.item(i,widget.COL_PREP).text(),widget.table.item(i,widget.COL_SYNC).text(),
        widget.table.cellWidget(i,widget.COL_GENERATOR),widget.table.cellWidget(i,widget.COL_ACTION_STYLE))
        for i in range(widget.table.rowCount())}
expected=rows();payload=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
selection=cmds.ls(selection=True,long=True);queue=cmds.undoInfo(query=True,undoName=True)
record_order=[r.record_id for r in widget.manager.records]
for state,expected_order in [('name_asc',[ids[1],ids[2],ids[0]]),('name_desc',ids),('timeline',ids)]*2:
    # Click our actual Qt header; no Autodesk hierarchy automation.
    header=widget.table.horizontalHeader()
    point=QtCore.QPoint(header.sectionViewportPosition(widget.COL_NAME)+25,header.height()//2)
    for kind,buttons in ((QtCore.QEvent.MouseButtonPress,QtCore.Qt.LeftButton),(QtCore.QEvent.MouseButtonRelease,QtCore.Qt.NoButton)):
        event=QtGui.QMouseEvent(kind,QtCore.QPointF(point),QtCore.QPointF(header.viewport().mapToGlobal(point)),QtCore.Qt.LeftButton,buttons,QtCore.Qt.NoModifier)
        app.sendEvent(header.viewport(),event)
    assert widget._table_sort==state
    assert order()==expected_order,(state,order())
    assert widget.selected_record_id()==ids[1]
    assert rows()==expected
    assert [r.record_id for r in widget.manager.records]==record_order
    assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==payload
    assert cmds.ls(selection=True,long=True)==selection
    assert cmds.undoInfo(query=True,undoName=True)==queue
widget._header_clicked(widget.COL_NAME);widget.refresh()
assert order()==[ids[1],ids[2],ids[0]] and widget.selected_record_id()==ids[1]
print('PASS default timeline / Name asc / Name desc / timeline cycle; duplicate names Start ascending; row objects, selection, scene and Undo untouched',flush=True)
canvas=ui.TimelineCanvas(tr.capture_layout(m));canvas.resize(1000,400);canvas.show();app.processEvents()
canvas.plan.move([ids[2]],1000000);canvas.fit();assert canvas.pixels==.4
for bound,factor in ((.4,.01),(4.,100)):
    canvas.zoom(factor,400);assert canvas.pixels==bound
    origin=canvas.origin;scroll=canvas.horizontalScrollBar().value()
    for _ in range(10):canvas.zoom(factor,700)
    assert canvas.origin==origin and canvas.horizontalScrollBar().value()==scroll
# Both angle-based mouse and pixel-based trackpad zoom, including zero-delta events.
for pixels,angle in ((QtCore.QPoint(),QtCore.QPoint(0,-120)),(QtCore.QPoint(0,15),QtCore.QPoint())):
    for _ in range(30):
        e=QtGui.QWheelEvent(QtCore.QPointF(400,100),QtCore.QPointF(400,100),pixels,angle,QtCore.Qt.NoButton,QtCore.Qt.ControlModifier,QtCore.Qt.ScrollUpdate,False)
        app.sendEvent(canvas.viewport(),e)
    assert canvas.pixels==(.4 if angle.y()<0 else 4.)
origin=canvas.origin
zero=QtGui.QWheelEvent(QtCore.QPointF(400,100),QtCore.QPointF(400,100),QtCore.QPoint(),QtCore.QPoint(),QtCore.Qt.NoButton,QtCore.Qt.ControlModifier,QtCore.Qt.ScrollEnd,False)
app.sendEvent(canvas.viewport(),zero);assert canvas.pixels==4 and canvas.origin==origin
canvas.selected={ids[0]}
app.sendEvent(canvas,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_F,QtCore.Qt.NoModifier))
assert canvas.pixels==4.
spans=[];canvas.spanChanged.connect(spans.append);canvas.viewport().repaint();app.processEvents()
assert spans and '4 px/frame' in spans[-1]
print('PASS wheel/trackpad/F/Fit All clamp 0.4–4; boundary no-op and displayed scale',flush=True)
canvas.close();widget.shutdown();stock.close();cmds.quit(force=True)
