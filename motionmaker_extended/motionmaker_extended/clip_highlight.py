"""Presentation-only native Time Slider drawing; never a selected time range."""
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
import maya.cmds as cmds


def primitives(start, end):
    unit = om.MTime.uiUnit()
    times = (om.MTime(start, unit), om.MTime(end, unit))
    primitive = omui.MTimeSliderDrawPrimitive
    return [
        primitive(primitive.kFilledRect, *times, om.MColor((0.12, 0.72, 0.80, 0.18)), 0.0, -1.0),
        primitive(primitive.kBracket if end > start else primitive.kVerticalLine,
                  *times, om.MColor((0.15, 0.85, 0.92, 0.95)), 0.0, 5.0),
    ]


class ClipHighlight:
    """Lazily own one non-editable draw context; no scene nodes or Qt hooks."""
    def __init__(self):
        self._manager = None
        self._draw_id = None
        self._range = None
        self._closed = False
        self._failed = False

    def update(self, record=None, animation=True):
        if self._closed:
            return
        target = ((record.start_frame, record.end_frame, om.MTime.uiUnit())
                  if record is not None and animation else None)
        if target == self._range:
            return
        if target is None:
            self.clear()
            return
        # Maya explicitly refuses custom-draw registration in batch mode.
        if cmds.about(batch=True) or self._failed:
            return
        try:
            if self._manager is None:
                self._manager = omui.MTimeSliderCustomDrawManager()
            if self._draw_id is None:
                draw_id = self._manager.registerCustomDrawOn('MotionMaker Extended Clip', 0)
                if draw_id < 0:
                    raise RuntimeError('Maya did not provide a Time Slider draw context')
                self._draw_id = draw_id
            self._manager.setDrawPrimitives(self._draw_id, primitives(*target[:2]))
            self._manager.requestTimeSliderRedraw()
            self._range = target
        except Exception as error:
            self.clear()
            self._failed = True
            cmds.warning('Extended Clip highlight unavailable: ' + str(error))

    def clear(self):
        if self._draw_id is not None:
            self._manager.deregisterCustomDraw(self._draw_id)
            self._manager.requestTimeSliderRedraw()
        self._draw_id = None
        self._range = None

    def shutdown(self):
        self.clear()
        self._closed = True
