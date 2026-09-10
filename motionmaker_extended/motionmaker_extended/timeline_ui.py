"""CPU-painted Qt timeline; every gesture edits only a TimelineLayoutPlan."""
from __future__ import annotations
import math
from PySide6 import QtCore, QtGui, QtWidgets
from . import clip_manager as cm, timeline_relocation as service


class TimelineCanvas(QtWidgets.QAbstractScrollArea):
    changed = QtCore.Signal()
    selectionChanged = QtCore.Signal()
    spanChanged = QtCore.Signal(str)
    LABEL = 150
    RULER = 30
    MIN_WIDTH = 40

    MIN_PIXELS = 0.4
    MAX_PIXELS = 4.0

    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.plan = plan
        self.labels = {}
        self.selected = set()
        self.pixels = 3.0
        self.origin = 0.0
        self.snap = True
        self.gap = 0
        self.snap_guide = None
        self.drag = None
        self.anchor = None
        self._rects = {}
        self._reserved_rects = {}
        self.rename_editor = None
        self._lanes = []
        self.setMinimumSize(500, 220)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.horizontalScrollBar().valueChanged.connect(self._scroll)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.reframe()

    def frame_x(self, time):
        return self.LABEL + (time-self.origin)*self.pixels

    def x_frame(self, x):
        return self.origin + (x-self.LABEL)/self.pixels

    def reframe(self):
        values = list(self.plan.clips.values())
        lo = min([0] + [c.start-self.plan.context for c in values])
        hi = max([100] + [c.end+self.plan.context for c in values])
        span = max(1, self.viewport().width()-self.LABEL) / self.pixels
        self._lo, self._hi = lo-span, hi+span
        self.origin = max(self._lo, min(self.origin, self._hi-span))
        bar = self.horizontalScrollBar()
        bar.blockSignals(True)
        bar.setRange(0, 1000000)
        bar.setPageStep(max(1, int(1000000*span / (self._hi-self._lo))))
        bar.setValue(round(1000000*(self.origin-self._lo)/(self._hi-self._lo-span)))
        bar.blockSignals(False)
        self.viewport().update()

    def _scroll(self, value):
        span = max(1, self.viewport().width()-self.LABEL)/self.pixels
        self.origin = self._lo + value/1000000*(self._hi-self._lo-span)
        self.viewport().update()

    def fit(self, selected=False):
        clips = [c for c in self.plan.clips.values() if not selected or c.record_id in self.selected]
        if not clips:
            return
        lo = min(c.start-self.plan.context for c in clips)
        hi = max(c.end+self.plan.context for c in clips)+1
        self.pixels = self._clamp_zoom((self.viewport().width()-self.LABEL-40)/max(1,hi-lo))
        self.origin = lo-20/self.pixels
        self.reframe()

    @classmethod
    def _clamp_zoom(cls, pixels):
        return max(cls.MIN_PIXELS, min(cls.MAX_PIXELS, pixels))

    def zoom(self, factor, x=None):
        pixels = self._clamp_zoom(self.pixels*factor)
        if pixels == self.pixels:
            return

        x = self.viewport().width()/2 if x is None else x
        frame = self.x_frame(x)
        self.pixels = pixels
        self.origin = frame-(x-self.LABEL)/self.pixels
        self.reframe()

    def wheelEvent(self, event):
        if event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
            delta = event.pixelDelta().y() or event.angleDelta().y()
            if delta:
                self.zoom(1.25 if delta > 0 else 0.8, event.position().x())
        elif event.modifiers() & QtCore.Qt.ShiftModifier or event.angleDelta().x():
            self.origin -= (event.angleDelta().x() or event.angleDelta().y())/self.pixels
            self.reframe()
        else:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-event.angleDelta().y())
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reframe()

    def _geometry(self):
        rects, reserved_rects, lanes = {}, {}, []
        y = self.RULER+10-self.verticalScrollBar().value()
        characters = sorted({c.character for c in self.plan.clips.values()})
        for character in characters:
            top, ends = y, []
            for c in sorted((c for c in self.plan.clips.values() if c.character == character), key=lambda c: (c.start,c.name)):
                x = self.frame_x(c.start)
                width = max(self.MIN_WIDTH, (c.end-c.start+1)*self.pixels)
                pre = max(4, self.plan.context*self.pixels)
                left, right = x-pre, x+width+pre
                row = next((i for i,end in enumerate(ends) if end <= left+1e-6), len(ends))
                if row == len(ends):
                    ends.append(right)
                else:
                    ends[row] = right
                rects[c.record_id] = QtCore.QRectF(x, top+row*64+18, width, 44)
                reserved_rects[c.record_id] = QtCore.QRectF(left,top+row*64+14,right-left,52)
            y += max(1,len(ends))*64+32
            lanes.append((character, top, y))
        self._rects, self._reserved_rects, self._lanes = rects, reserved_rects, lanes
        self.verticalScrollBar().setRange(0, max(0,int(y+self.verticalScrollBar().value()-self.viewport().height())))
        self.verticalScrollBar().setPageStep(self.viewport().height())

    def paintEvent(self, event):
        self._geometry()
        p = QtGui.QPainter(self.viewport())
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.viewport().rect(), QtGui.QColor('#24282e'))
        invalid = self.plan.conflicts()
        for character, top, bottom in self._lanes:
            p.setPen(QtGui.QColor('#414750'))
            p.drawLine(0, int(bottom-5), self.viewport().width(), int(bottom-5))
        p.save()
        p.setClipRect(self.LABEL,self.RULER,self.viewport().width()-self.LABEL,self.viewport().height()-self.RULER)
        for key, rect in self._rects.items():
            if not self._reserved_rects[key].intersects(QtCore.QRectF(self.viewport().rect())):
                continue
            c = self.plan.clips[key]
            selected = key in self.selected
            ghost = self._reserved_rects[key]
            p.fillRect(ghost,QtGui.QColor(90,155,190,65 if selected else 35))
            p.setPen(QtGui.QPen(QtGui.QColor('#b5e3f2' if selected else '#75929c'),2 if selected else 1,QtCore.Qt.DashLine))
            p.drawRect(ghost)
            if self.plan.context*self.pixels > 28:
                p.drawText(QtCore.QRectF(ghost.x(),ghost.y()+17,rect.x()-ghost.x(),20),QtCore.Qt.AlignCenter,'Pre')
                p.drawText(QtCore.QRectF(rect.right(),ghost.y()+17,ghost.right()-rect.right(),20),QtCore.Qt.AlignCenter,'Post')
            dirty = c != self.plan.original.get(key)
            color = '#9c4547' if key in invalid else '#387d96' if selected else '#6c6046' if dirty else '#465965'
            p.setPen(QtGui.QPen(QtGui.QColor('#b5e3f2' if selected else '#73818b'),2 if selected else 1))
            p.setBrush(QtGui.QColor(color))
            p.drawRoundedRect(rect,4,4)
            if dirty:
                p.save()
                p.setClipRect(rect.adjusted(2,2,-2,-2))
                p.fillRect(rect,QtGui.QBrush(QtGui.QColor(245,193,80,45),QtCore.Qt.BDiagPattern))
                p.fillRect(QtCore.QRectF(rect.x()+2,rect.y()+2,rect.width()-4,3),QtGui.QColor('#f5c150'))
                p.restore()
            p.setPen(QtGui.QColor('#ffffff'))
            text = c.name
            p.drawText(rect.adjusted(5,3,-5,-20),QtCore.Qt.AlignLeft|QtCore.Qt.AlignVCenter,
                       p.fontMetrics().elidedText(text,QtCore.Qt.ElideRight,max(1,int(rect.width()-10))))
            p.setPen(QtGui.QColor('#d6e2e7'))
            label = f'{c.start:.12g}–{c.end:.12g}  · {c.end-c.start+1:.12g}f'
            p.drawText(rect.adjusted(5,23,-5,-2),QtCore.Qt.AlignLeft|QtCore.Qt.AlignVCenter,
                       p.fontMetrics().elidedText(label,QtCore.Qt.ElideRight,max(1,int(rect.width()-10))))
        if self.snap_guide is not None:
            p.setPen(QtGui.QPen(QtGui.QColor('#f6d273'),1,QtCore.Qt.DashLine))
            x = int(self.frame_x(self.snap_guide))
            p.drawLine(x,self.RULER,x,self.viewport().height())
        p.restore()
        p.fillRect(0,0,self.viewport().width(),self.RULER,QtGui.QColor('#303740'))
        raw = 90/self.pixels
        power = 10**math.floor(math.log10(max(raw,1)))
        step = next((n*power for n in (1,2,5,10) if n*power >= raw),10*power)
        start = math.floor(self.origin/step)*step
        for i in range(int((self.viewport().width()-self.LABEL)/self.pixels/step)+3):
            t = start+i*step
            x = int(self.frame_x(t))
            if x < self.LABEL:
                continue
            p.setPen(QtGui.QColor('#c7cdd5'))
            p.drawLine(x,22,x,self.RULER)
            p.drawText(x+3,18,f'{t:.12g}')
        p.fillRect(0,0,self.LABEL,self.viewport().height(),QtGui.QColor('#30343b'))
        p.setPen(QtGui.QColor('#aeb8c4'))
        p.drawText(10,20,'CHARACTER / frame →')
        for character,top,bottom in self._lanes:
            name = self.labels.get(character, character)
            p.drawText(QtCore.QRectF(8,max(self.RULER,top+15),self.LABEL-16,40),QtCore.Qt.TextWordWrap,name)
        p.end()
        self.spanChanged.emit(f'Visible {self.origin:.1f} – {self.x_frame(self.viewport().width()):.1f}   |   {self.pixels:.3g} px/frame')

    def _hit(self, point):
        if point.x() < self.LABEL or point.y() < self.RULER:
            return None
        return next((key for key, rect in reversed(list(self._rects.items())) if rect.contains(point)),None)

    def mousePressEvent(self, event):
        self.finish_rename()
        self.setFocus()
        if event.button() != QtCore.Qt.LeftButton:
            return super().mousePressEvent(event)
        key = self._hit(event.position())
        mods = event.modifiers()
        if key is None:
            self.selected.clear()
        elif mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
            self.selected.symmetric_difference_update({key})
        elif mods & QtCore.Qt.ShiftModifier and self.anchor:
            keys = [c.record_id for c in sorted(self.plan.clips.values(),key=lambda c:(c.character,c.start))]
            a,b = sorted((keys.index(key),keys.index(self.anchor)))
            self.selected.update(keys[a:b+1])
        elif key not in self.selected:
            self.selected = {key}
        self.anchor = key
        if key in self.selected:
            self.drag = (self.x_frame(event.position().x()),dict(self.plan.clips),key)
        self.selectionChanged.emit()
        self.viewport().update()

    def mouseMoveEvent(self, event):
        if self.drag:
            start, baseline, key = self.drag
            self.plan.clips = dict(baseline)
            delta = self.x_frame(event.position().x())-start
            self.snap_guide = None
            if self.snap and not event.modifiers() & QtCore.Qt.ShiftModifier:
                delta,self.snap_guide = self.plan.snap_delta(self.selected,delta,10/self.pixels,self.gap)
            else:
                delta = round(delta)
            self.plan.move(self.selected,delta)
            c = self.plan.clips[key]
            QtWidgets.QToolTip.showText(event.globalPosition().toPoint(),f'{c.name}: {c.start:.12g}–{c.end:.12g}  Δ {delta:+.12g}',self)
            self.changed.emit()
        else:
            key = self._hit(event.position())
            if key:
                c = self.plan.clips[key]
                old = self.plan.original.get(key,c)
                def label(uuid):
                    return self.labels.get(uuid, uuid)
                QtWidgets.QToolTip.showText(event.globalPosition().toPoint(),
                    f'{c.name}\nOld {old.start:.12g}–{old.end:.12g}\nProposed {c.start:.12g}–{c.end:.12g}\n'
                    f'Duration {c.end-c.start+1:.12g} frames\nCharacter {label(c.character)}\n'
                    f'Generator {label(c.generator)}\nAction Style {label(c.action_style)}',self)
            else:
                QtWidgets.QToolTip.hideText()
        self.viewport().update()

    def mouseReleaseEvent(self,event):
        self.drag = None
        self.snap_guide = None
        self.reframe()
        self.changed.emit()

    def mouseDoubleClickEvent(self,event):
        key = self._hit(event.position())
        if key:
            self.begin_rename(key)

    def begin_rename(self, key):
        self.finish_rename()
        self.drag = None
        self._rename_key = key
        editor = QtWidgets.QLineEdit(self.plan.clips[key].name, self.viewport())
        self.rename_editor = editor
        rect = self._rects[key].toRect()
        rect.setWidth(max(160,rect.width()))
        rect.setHeight(28)
        rect.moveLeft(max(self.LABEL,min(rect.x(),self.viewport().width()-rect.width())))
        editor.setGeometry(rect)
        editor.installEventFilter(self)
        editor.returnPressed.connect(self.finish_rename)
        editor.show()
        editor.setFocus()
        editor.selectAll()

    def eventFilter(self, obj, event):
        if obj is self.rename_editor:
            if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                self.finish_rename(cancel=True)
                return True
            if event.type() == QtCore.QEvent.FocusOut:
                self.finish_rename()
        return super().eventFilter(obj,event)

    def finish_rename(self, cancel=False):
        editor = self.rename_editor
        if editor is None:
            return
        self.rename_editor = None
        text = editor.text().strip()
        if not cancel and text:
            self.plan.rename(self._rename_key,text)
        editor.hide()
        editor.deleteLater()
        self.changed.emit()
        self.viewport().update()


    def keyPressEvent(self,event):
        if event.key() == QtCore.Qt.Key_F:
            self.fit(selected=True)
        elif event.matches(QtGui.QKeySequence.SelectAll):
            self.selected = set(self.plan.clips)
            self.selectionChanged.emit()
            self.viewport().update()
        elif event.key() == QtCore.Qt.Key_Escape and self.drag:
            self.plan.clips = self.drag[1]
            self.drag = None
            self.snap_guide = None
            self.changed.emit()
            self.viewport().update()
        else:
            super().keyPressEvent(event)


class TimelineManagerDialog(QtWidgets.QDialog):
    def __init__(self, manager, on_applied=None, parent=None, generator_provider=None, duration=100):
        super().__init__(parent)
        self.manager = manager
        self.on_applied = on_applied
        self.generator_provider = generator_provider
        self.setWindowTitle('Clip Timeline Manager — Layout Preview')
        self.setWindowModality(QtCore.Qt.WindowModal)
        self.resize(1080,600)
        layout = QtWidgets.QVBoxLayout(self)
        toolbar = QtWidgets.QHBoxLayout()
        layout.addLayout(toolbar)
        self.canvas = TimelineCanvas(service.capture_layout(manager), self)
        self._load_labels()
        def button(text, callback):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(callback)
            toolbar.addWidget(b)
            return b
        button('Fit All',lambda:self.canvas.fit())
        def separator():
            line=QtWidgets.QFrame()
            line.setFrameShape(QtWidgets.QFrame.VLine)
            toolbar.addWidget(line)
        separator()
        button('Compact All',lambda:self._compact(False))
        button('Compact Selected',lambda:self._compact(True))
        self.order = QtWidgets.QComboBox()
        self.order.addItems(['Order: Timeline','Order: Name'])
        self.order.setToolTip('Order used when Compact is pressed; each Character packs independently.')
        toolbar.addWidget(self.order)
        separator()
        self.add_button = button('Add Clip',self.add_clip)
        toolbar.addWidget(QtWidgets.QLabel('Duration:'))
        self.duration_spin = QtWidgets.QSpinBox()
        self.duration_spin.setRange(1,1000000)
        self.duration_spin.setValue(duration)
        self.duration_spin.setSuffix(' frames')
        self.duration_spin.setToolTip('Default duration for new Clips only.')
        toolbar.addWidget(self.duration_spin)
        self.delete_button = button('Delete Clip',self.delete_clips)
        toolbar.addStretch()
        button('Reset',self.reset)
        options = QtWidgets.QHBoxLayout()
        self.snap = QtWidgets.QCheckBox('Snap reserved edges')
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda value:setattr(self.canvas,'snap',value))
        options.addWidget(self.snap)
        options.addWidget(QtWidgets.QLabel('Gap:'))
        gap = QtWidgets.QSpinBox()
        gap.setRange(0,100000)
        gap.setSuffix(' f')
        gap.valueChanged.connect(lambda value:setattr(self.canvas,'gap',value))
        options.addWidget(gap)
        options.addWidget(QtWidgets.QLabel('Ctrl/Cmd+wheel zoom · Shift+wheel scroll · F frame selection · Shift-drag bypass edge snap'))
        options.addStretch()
        layout.addLayout(options)
        layout.addWidget(self.canvas,1)
        self.span = QtWidgets.QLabel()
        layout.addWidget(self.span)
        self.status = QtWidgets.QLabel()
        layout.addWidget(self.status)
        note = QtWidgets.QLabel('Preview only. Ctrl/Cmd-click toggles selection; Shift-click selects a range. '
                               'Short blocks stay selectable and stack within their Character lane. '
                               'Pre/Post always visible. Gold stripe = pending edit. Double-click to rename; F to frame. Add/Delete/Rename are preview-only until Apply.')
        note.setWordWrap(True)
        layout.addWidget(note)
        footer = QtWidgets.QHBoxLayout()
        footer.addStretch()
        self.apply_button = QtWidgets.QPushButton('Apply…')
        self.apply_button.clicked.connect(self.apply_layout)
        cancel = QtWidgets.QPushButton('Cancel')
        cancel.clicked.connect(self.reject)
        footer.addWidget(self.apply_button)
        footer.addWidget(cancel)
        layout.addLayout(footer)
        self.canvas.changed.connect(self._changed)
        self.canvas.selectionChanged.connect(self._changed)
        self.canvas.spanChanged.connect(self.span.setText)
        self._changed()
        QtCore.QTimer.singleShot(0,self.canvas.fit)

    def _load_labels(self):
        labels = {}
        for c in self.canvas.plan.clips.values():
            resolved = self.manager.resolve(service._as_record(c))
            labels[c.character] = cm.short_name(resolved.character)
            labels[c.generator] = cm.short_name(resolved.generator)
            labels[c.action_style] = cm.action_style_display_name(resolved.action_style)
        self.canvas.labels = labels

    def _changed(self):
        conflicts = self.canvas.plan.conflicts()
        count = len(self.canvas.plan.moved)
        self.status.setText(f'{count} moved · {len(self.canvas.plan.added)} added · {len(self.canvas.plan.deleted)} deleted · {len(self.canvas.plan.renamed)} renamed · {len(self.canvas.selected)} selected' +
                            (f' · Reserved overlap: {len(conflicts)} Clips — resolve before Apply' if conflicts else ' · Layout valid'))
        self.status.setStyleSheet('color: #ef8888' if conflicts else '')
        self.apply_button.setEnabled(self.canvas.plan.dirty and not conflicts)
        self.delete_button.setEnabled(bool(self.canvas.selected))

    def _compact(self, selected):
        if selected and not self.canvas.selected:
            return
        self.canvas.plan.compact(self.canvas.selected if selected else None,
                                 'name' if self.order.currentIndex() else 'timeline',self.canvas.gap)
        self.canvas.reframe()
        self._changed()

    def add_clip(self):
        self.canvas.finish_rename()
        try:
            generator = self.generator_provider() if self.generator_provider else ''
            if not generator and self.canvas.selected:
                c = self.canvas.plan.clips[next(iter(self.canvas.selected))]
                generator = cm.resolve_uuid(c.generator, cm.GENERATOR_NODE_TYPE)
            if not generator:
                generators = cm.generator_nodes()
                generator = generators[0] if generators else ''
            c = service.propose_add(self.manager,self.canvas.plan,generator,self.duration_spin.value())
            self.canvas.selected = {c.record_id}
            self._load_labels()
            self.canvas.reframe()
            self.canvas.fit(True)
            self._changed()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self,'Add Clip',str(exc))

    def delete_clips(self):
        self.canvas.finish_rename()
        self.canvas.plan.delete(self.canvas.selected)
        self.canvas.selected.clear()
        self.canvas.anchor = None
        self.canvas.reframe()
        self._changed()

    def reset(self):
        self.canvas.finish_rename(cancel=True)
        try:
            self.manager.load()
            self.canvas.plan = service.capture_layout(self.manager)
            self.canvas.selected.clear()
            self._load_labels()
            self.canvas.fit()
            self._changed()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self,'Reset failed',str(exc))

    def apply_layout(self):
        self.canvas.finish_rename()
        try:
            plan = service.preflight(self.manager,self.canvas.plan)
            review = QtWidgets.QDialog(self)
            review.setWindowTitle('Review timeline relocation')
            review.resize(780,450)
            box = QtWidgets.QVBoxLayout(review)
            box.addWidget(QtWidgets.QLabel('All scene changes occur together. One Maya Undo restores this Apply.'))
            report = QtWidgets.QPlainTextEdit(plan.report())
            report.setReadOnly(True)
            box.addWidget(report)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply|QtWidgets.QDialogButtonBox.Cancel)
            apply_button = buttons.button(QtWidgets.QDialogButtonBox.Apply)
            if plan.conflicts:
                apply_button.setText('Clear Conflicts & Apply')
                review.setWindowTitle('Unmanaged destination keys — explicit overwrite required')
            apply_button.clicked.connect(review.accept)
            buttons.rejected.connect(review.reject)
            box.addWidget(buttons)
            if review.exec() != QtWidgets.QDialog.Accepted:
                return
            applied = service.relocate_clips(self.manager,self.canvas.plan,force=bool(plan.conflicts))
            self.last_apply_report = applied.report()
            if applied.interpolation_diagnostics:
                # Non-modal final report; never a second confirmation or Force flow.
                from maya import cmds
                cmds.warning(self.last_apply_report)
            if self.on_applied:
                self.on_applied()
            self.accept()
        except Exception as exc:
            message = QtWidgets.QMessageBox(self)
            message.setWindowTitle('Timeline hard error — Apply stopped')
            message.setIcon(QtWidgets.QMessageBox.Critical)
            message.setText(str(exc).split('\n')[0])
            message.setDetailedText(str(exc))
            message.exec()
