"""Offscreen native Qt timeline interactions; no hierarchy automation."""
import sys,os
from PySide6 import QtCore,QtWidgets,QtGui
app=QtWidgets.QApplication([])
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motionmaker_extended import clip_manager as cm, timeline_ui as ui
cmds.loadPlugin('motionMaker',quiet=True)
cmds.currentUnit(time='film')
c=cmds.motionMaker(addCharacter='adsk_canine',namespace='timeline_ui',characterVersion=1)[0]
g=cmds.motionMaker(c,addGenerator=True)[0]
cmds.motionMaker(g,addPathLocator=True)
a=cmds.motionMaker(g,addActionStyle='basic_wolf')[0]
m=cm.ClipManager()
rs=[m.add(name,g,a,s,s+length) for name,s,length in [('Walk Forward',25,100),('Turn Left',220,50),('Jump',500,80),('Distant Run',1000000,100)]]
cmds.undoInfo(openChunk=True,chunkName='user edit')
cmds.setAttr(g+'.generatorEnabled',True)
cmds.undoInfo(closeChunk=True)
queue=cmds.undoInfo(query=True,undoName=True)
payload=cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)
nodes=cmds.ls(long=True)
dialog=ui.TimelineManagerDialog(m)
dialog.show();app.processEvents()
canvas=dialog.canvas
canvas.fit();app.processEvents()
assert all(r.width()>=40 for r in canvas._rects.values())
assert canvas.horizontalScrollBar().maximum()>0
assert canvas.pixels==0.4
canvas.horizontalScrollBar().setValue(canvas.horizontalScrollBar().maximum())
assert canvas.x_frame(canvas.viewport().width())>1000000
canvas.selected={rs[0].record_id}
canvas.fit(True);app.processEvents()
assert canvas.pixels>1
x=400
before=canvas.x_frame(x)
canvas.zoom(1.25,x)
assert abs(canvas.x_frame(x)-before)<1e-6
app.processEvents()
point=canvas._rects[rs[0].record_id].center().toPoint()
def mouse(kind, point, button, buttons, modifiers=QtCore.Qt.NoModifier):
    event=QtGui.QMouseEvent(kind,QtCore.QPointF(point),QtCore.QPointF(canvas.viewport().mapToGlobal(point)),button,buttons,modifiers)
    app.sendEvent(canvas.viewport(),event)
mouse(QtCore.QEvent.MouseButtonPress,point,QtCore.Qt.LeftButton,QtCore.Qt.LeftButton)
mouse(QtCore.QEvent.MouseMove,point+QtCore.QPoint(50,0),QtCore.Qt.NoButton,QtCore.Qt.LeftButton)
mouse(QtCore.QEvent.MouseButtonRelease,point+QtCore.QPoint(50,0),QtCore.Qt.LeftButton,QtCore.Qt.NoButton)
app.processEvents()
assert canvas.plan.moved
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==payload
assert cmds.undoInfo(query=True,undoName=True)==queue
canvas.plan.reset();canvas.fit();app.processEvents()
# Same-lane tiny blocks are vertically separated at Fit All, not unclickable overlaps.
rects=[canvas._rects[r.record_id] for r in rs[:3]]
assert all(not a.intersects(b) for i,a in enumerate(rects) for b in rects[i+1:])
canvas.selected.clear()
for r in rs[:2]:
    point=canvas._rects[r.record_id].center().toPoint()
    mouse(QtCore.QEvent.MouseButtonPress,point,QtCore.Qt.LeftButton,QtCore.Qt.LeftButton,QtCore.Qt.ControlModifier)
    mouse(QtCore.QEvent.MouseButtonRelease,point,QtCore.Qt.LeftButton,QtCore.Qt.NoButton,QtCore.Qt.ControlModifier)
assert len(canvas.selected)==2
canvas.selected={r.record_id for r in rs}
dialog._compact(True);app.processEvents()
assert not canvas.plan.conflicts()
assert dialog.apply_button.isEnabled()
canvas.fit();app.processEvents()
dialog.grab().save('/tmp/mme_timeline_ui.png')
dialog.reject();app.processEvents()
assert cmds.getAttr(m.metadata_node+'.'+cm.DATA_ATTR)==payload
assert cmds.ls(long=True)==nodes
assert cmds.undoInfo(query=True,undoName=True)==queue
print('TIMELINE UI: fit, zoom anchor, scrolling, minimum width, native mouse drag, multi-select, compact, Cancel and clean undo passed',flush=True)
cmds.quit(force=True)
