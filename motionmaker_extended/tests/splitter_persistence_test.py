"""Internal editor splitter persistence is UI-only and fails safe."""
from PySide6 import QtCore, QtWidgets
from shiboken6 import getCppPointer

app = QtWidgets.QApplication([])

import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds

from motionmaker_extended import editor
from motionmaker_extended.editor import (
    DEFAULT_SPLITTER_SIZES,
    MotionMakerExtendedWindow,
    SPLITTER_SETTINGS_APPLICATION,
    SPLITTER_SETTINGS_ORGANIZATION,
    SPLITTER_STATE_KEY,
)


cmds.loadPlugin('motionMaker', quiet=True)
cmds.file(new=True, force=True)
main_window = QtWidgets.QMainWindow()
original_mqt = editor.omui.MQtUtil


class HostMQtUtil:
    @staticmethod
    def mainWindow():
        return int(getCppPointer(main_window)[0])

    def __getattr__(self, name):
        return getattr(original_mqt, name)


editor.omui.MQtUtil = HostMQtUtil()
settings = QtCore.QSettings(
    SPLITTER_SETTINGS_ORGANIZATION, SPLITTER_SETTINGS_APPLICATION
)
had_setting = settings.contains(SPLITTER_STATE_KEY)
prior_setting = settings.value(SPLITTER_STATE_KEY)


def dispose(window):
    window.shutdown()
    window.close()
    window.deleteLater()
    app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    app.processEvents()


try:
    settings.remove(SPLITTER_STATE_KEY)
    settings.sync()
    first = MotionMakerExtendedWindow(parent=main_window)
    assert first._restore_splitter_state() is False
    default_sizes = first.splitter.sizes()
    assert len(default_sizes) == 2 and all(size > 0 for size in default_sizes)
    assert DEFAULT_SPLITTER_SIZES == (560, 260)
    default_state = first.splitter.saveState()

    cmds.flushUndo()
    undo_before = cmds.undoInfo(query=True, undoName=True)
    first.splitter.setSizes([310, 510])
    # The production signal calls this slot for each real handle drag. Calling
    # the slot directly keeps this Qt test free from synthetic input.
    first._save_splitter_state()
    assert cmds.undoInfo(query=True, undoName=True) == undo_before
    saved = settings.value(SPLITTER_STATE_KEY)
    assert isinstance(saved, QtCore.QByteArray) and not saved.isEmpty()
    expected_state = first.splitter.saveState()
    dispose(first)

    reopened = MotionMakerExtendedWindow(parent=main_window)
    assert reopened._restore_splitter_state() is True
    assert reopened.splitter.saveState() == expected_state
    assert cmds.undoInfo(query=True, undoName=True) == undo_before
    dispose(reopened)

    settings.setValue(SPLITTER_STATE_KEY, QtCore.QByteArray(b'invalid-state'))
    settings.sync()
    fallback = MotionMakerExtendedWindow(parent=main_window)
    assert fallback._restore_splitter_state() is False
    assert fallback.splitter.saveState() == default_state
    assert cmds.undoInfo(query=True, undoName=True) == undo_before
    dispose(fallback)
finally:
    editor.omui.MQtUtil = original_mqt
    if had_setting:
        settings.setValue(SPLITTER_STATE_KEY, prior_setting)
    else:
        settings.remove(SPLITTER_STATE_KEY)
    settings.sync()

print('PASS splitter missing/invalid fallback, move/save/reopen restore and no Undo pollution', flush=True)
cmds.quit(force=True)
