"""Real Qt widget lifecycle with a simulated Maya workspace host.

mayapy cannot instantiate a workspaceControl. Native UI persistence/restart is
manual; this tests our uiScript contract, attachment and callback lifecycle.
"""
from PySide6 import QtWidgets,QtCore
from shiboken6 import getCppPointer,isValid
app=QtWidgets.QApplication([])
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
from motionmaker_extended import launcher as l
cmds.loadPlugin('motionMaker',quiet=True)
main_window=QtWidgets.QMainWindow()
controls={};attachments=[];docks=[];in_script=False
original_workspace=l.cmds.workspaceControl
original_mqt=l.omui.MQtUtil
class Host:
    @staticmethod
    def mainWindow(): return int(getCppPointer(main_window)[0])
    def __getattr__(self,name): return getattr(original_mqt,name)
    @staticmethod
    def getCurrentParent(): return Host.findControl(l.CONTROL_NAME)
    @staticmethod
    def findControl(name):
        return int(getCppPointer(controls[name]['widget'])[0]) if name in controls else None
    @staticmethod
    def addWidgetToMayaLayout(widget,parent):
        from shiboken6 import wrapInstance
        child=wrapInstance(widget,QtWidgets.QWidget);host=wrapInstance(parent,QtWidgets.QWidget)
        if child.parentWidget() is not host:host.layout().addWidget(child)
        attachments.append((widget,parent))
def workspace(name,**kw):
    global in_script
    if kw.get('query') or kw.get('q'):
        if kw.get('visible'): return controls[name].get('visible',True)
        return name in controls
    if not (kw.get('edit') or kw.get('e')):
        assert name not in controls
        host=QtWidgets.QWidget();QtWidgets.QVBoxLayout(host)
        controls[name]=dict(kw,widget=host)
        in_script=True
        try: exec(kw['uiScript'],{})
        finally: in_script=False
    else:
        assert not in_script, "restore uiScript must not edit its host"
        controls[name].update(kw)
        if kw.get('restore'): controls[name]['visible']=True
        if kw.get('close'):
            controls[name]['visible']=False
            exec(controls[name]['closeCommand'],{})
        if 'dockToMainWindow' in kw:docks.append(kw['dockToMainWindow'])
    return name
try:
    l.cmds.workspaceControl=workspace;l.omui.MQtUtil=Host()
    first=l.show();assert first is l.show()
    assert len(attachments)==1
    assert len(controls)==1 and controls[l.CONTROL_NAME]['retain']
    assert controls[l.CONTROL_NAME]['uiScript']==l.RESTORE_SCRIPT
    assert controls[l.CONTROL_NAME]['checksPlugins']
    assert not controls[l.CONTROL_NAME]['loadImmediately']
    assert len(docks)==1
    assert first.extended_controls._scene_callbacks
    l.close();assert not first.extended_controls._scene_callbacks
    assert l.restore() is None and l._WINDOW is None
    # Old callback strings remain callable; explicit show migrates their flags.
    controls[l.CONTROL_NAME]["uiScript"]="import motionmaker_extended; motionmaker_extended.restore()"
    second=l.show();assert second is not first
    assert controls[l.CONTROL_NAME]["uiScript"]==l.RESTORE_SCRIPT
    app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
    assert l._WINDOW is second and isValid(second)
    assert len(docks)==1 # reopening respects user's saved dock placement
    # A restarted Python process has no singleton but a persisted Maya parent.
    l._workspace_closed();app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
    exec(controls[l.CONTROL_NAME]['uiScript'],{})
    restored=l._WINDOW
    assert restored is not None and restored.extended_controls._scene_callbacks
    assert restored is l.restore() and len(controls)==1 and len(docks)==1
    l.close();assert not restored.extended_controls._scene_callbacks
    assert l.restore(from_ui_script=True) is None
    del controls[l.CONTROL_NAME]
    assert l.restore() is None
finally:
    l.cmds.workspaceControl=original_workspace;l.omui.MQtUtil=original_mqt
print('WORKSPACE_RESTORE_CONTRACT_PASS (real Qt; simulated Maya host; restart requires manual UI validation)',flush=True)
cmds.quit(force=True)
