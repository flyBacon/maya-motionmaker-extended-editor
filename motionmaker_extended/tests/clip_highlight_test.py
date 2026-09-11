"""Real Maya selection state + real draw primitives; batch draw host is simulated."""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch
from PySide6 import QtWidgets
app=QtWidgets.QApplication([])
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
import maya.api.OpenMaya as om
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motionmaker_extended import clip_highlight as ch, pose_keys, clip_manager as cm

class DrawHost:
    def __init__(self): self.live={}; self.next=0; self.redraws=0
    def registerCustomDrawOn(self,name,layer):
        self.next+=1; self.live[self.next]=[]; return self.next
    def setDrawPrimitives(self,ident,items): self.live[ident]=items
    def requestTimeSliderRedraw(self): self.redraws+=1
    def deregisterCustomDraw(self,ident): del self.live[ident]

cmds.file(new=True,force=True); cmds.currentUnit(time='film')
a=SimpleNamespace(start_frame=25.,end_frame=124.)
b=SimpleNamespace(start_frame=200.,end_frame=239.)
host=DrawHost(); overlay=ch.ClipHighlight()
cmds.playbackOptions(minTime=1,maxTime=148,selectionVisible=False)
cmds.undoInfo(state=True); cmds.flushUndo()
with patch.object(ch.omui,'MTimeSliderCustomDrawManager',return_value=host), patch.object(ch.cmds,'about',return_value=False):
    overlay.update(a)
    assert pose_keys.time_slider_selection_range() is None
    assert cmds.playbackOptions(query=True,minTime=True)==1
    assert cmds.playbackOptions(query=True,maxTime=True)==148
    assert cmds.undoInfo(query=True,undoQueueEmpty=True)
    assert len(host.live)==1
    drawn=host.live[overlay._draw_id]
    assert all(p.startTime.asUnits(om.MTime.uiUnit())==25 and p.endTime.asUnits(om.MTime.uiUnit())==124 for p in drawn)
    # Set the same native inclusive state used by explicit Shift-selection.
    cmds.playbackOptions(selectionVisible=True,selectionStartTime=50,selectionEndTime=63)
    cmds.flushUndo()
    for _ in range(5): overlay.update(b); overlay.update(a)
    assert pose_keys.time_slider_selection_range()==(50,63)
    assert cmds.undoInfo(query=True,undoQueueEmpty=True)
    overlay.update(b,animation=False); assert not host.live
    assert pose_keys.time_slider_selection_range()==(50,63)
    overlay.update(b); assert len(host.live)==1
    overlay.update(); assert not host.live
    overlay.update(a); overlay.shutdown(); overlay.shutdown(); assert not host.live
    overlay.update(b); assert not host.live
assert not cmds.ls(type='timeSliderBookmark')
print('PASS native primitives, output endpoints, untouched playback and user range, no Undo, idempotent cleanup',flush=True)

# Actual Clip UI integration; renderer remains a batch-only test double.
cmds.loadPlugin('motionMaker',quiet=True)
c=cmds.motionMaker(addCharacter='adsk_canine',namespace='highlight',characterVersion=1)[0]
g=cmds.motionMaker(c,addGenerator=True)[0];cmds.motionMaker(g,addPathLocator=True)
action=cmds.motionMaker(g,addActionStyle='basic_wolf')[0]
from motionmaker_extended.clip_ui import ClipManagerWidget
from motionmaker_extended.editor import _EmbeddedMOMAWindow
stock=_EmbeddedMOMAWindow(parent=None); widget=ClipManagerWidget(stock)
r1=widget.manager.add('A',g,action,25,124);r2=widget.manager.add('B',g,action,200,239)
widget.refresh(); host=DrawHost()
# Only highlight's about() needs the interactive result; no event-loop execution inside the patch.
original_update=widget._clip_highlight.update
def update(*args,**kwargs):
    with patch.object(ch.omui,'MTimeSliderCustomDrawManager',return_value=host), patch.object(ch.cmds,'about',return_value=False):
        return original_update(*args,**kwargs)
widget._clip_highlight.update=update
for record in (r1,r2):
    widget._restore_selection(record.record_id)
    assert widget._clip_highlight._range[:2]==(record.start_frame,record.end_frame)
    assert cmds.playbackOptions(query=True,minTime=True)==record.start_frame-24
    assert cmds.playbackOptions(query=True,maxTime=True)==record.end_frame+24
from motionmaker_extended import workspace_mode
widget._set_workspace_mode(workspace_mode.ROOT_MOTION); assert not host.live
widget._set_workspace_mode(workspace_mode.ANIMATION)
assert widget._clip_highlight._range[:2]==(200.,239.)
assert cmds.playbackOptions(query=True,minTime=True)==176
assert cmds.playbackOptions(query=True,maxTime=True)==263
# UI Generate Selection receives only the explicit inclusive range, never the draw range.
cmds.playbackOptions(selectionVisible=True,selectionStartTime=205,selectionEndTime=211)
generated=[]
with patch.object(widget.manager,'generate_selection',side_effect=lambda record,start,end:generated.append((record.record_id,start,end))):
    widget.generate_selection()
assert generated==[(r2.record_id,205.,211.)]
assert widget._clip_highlight._range[:2]==(200.,239.)
widget.table.clearSelection(); widget.table.setCurrentCell(-1,-1)
widget._selection_changed(); assert not host.live
widget._restore_selection(r1.record_id)
cmds.file(new=True,force=True); assert not host.live
widget.shutdown();stock.close()
assert widget._scene_callbacks==[]
with patch.object(widget._clip_highlight,'clear') as cleared:
    cmds.file(new=True,force=True)
    cleared.assert_not_called()
print('PASS actual Clip selection, Pre/Post playback, deselection and scene/close cleanup',flush=True)
cmds.quit(force=True)
