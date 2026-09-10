"""Scoped QWidget shortcut filtering: no application-wide Python QObject filter."""
from PySide6 import QtWidgets,QtCore,QtGui
app=QtWidgets.QApplication([])
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
from motionmaker_extended.editor import _GenerateSelectedKeyFilter
from motionmaker_extended import viewport_focus
from types import SimpleNamespace
window=QtWidgets.QWidget();layout=QtWidgets.QVBoxLayout(window)
button=QtWidgets.QPushButton('Generate');edit=QtWidgets.QLineEdit();layout.addWidget(button);layout.addWidget(edit)
viewport=QtWidgets.QWidget();viewport.setFocusPolicy(QtCore.Qt.StrongFocus)
counts=[]
window.extended_controls=SimpleNamespace(selected_record=lambda:True,table=SimpleNamespace(state=lambda:None),
    _viewport_focus=SimpleNamespace(last_panel='testPanel'),generate_selected=lambda:counts.append(1))
class Observed(_GenerateSelectedKeyFilter):
    def eventFilter(self,obj,event):
        assert isinstance(obj,QtWidgets.QWidget)
        return super().eventFilter(obj,event)
f=Observed(window);f.start()
window.show();window.activateWindow();button.setFocus();app.processEvents()
assert f._watched is button
# Deliver native Qt key events through installed filters, not direct method calls.
def key(widget):
    app.sendEvent(widget,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_G,QtCore.Qt.AltModifier))
key(button);assert len(counts)==1
edit.setFocus();app.processEvents();key(edit);assert len(counts)==1
# Unrelated native QObject creation/property traffic must never enter the filter.
obj=QtCore.QObject();obj.setProperty('probe',True)
original=viewport_focus.is_model_panel_widget
try:
    viewport_focus.is_model_panel_widget=lambda w,p:w is viewport
    viewport.show();viewport.activateWindow();viewport.setFocus();app.processEvents()
    key(viewport);assert len(counts)==2
    f.shutdown();key(viewport);assert len(counts)==2 and f._watched is None
finally:viewport_focus.is_model_panel_widget=original
window.close();viewport.close()
print('STARTUP_KEY_FILTER_PASS: own widget/viewport/editing/shutdown; no application QObject filtering',flush=True)
cmds.quit(force=True)
