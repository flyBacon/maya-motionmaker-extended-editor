"""Narrow undo-state guards for Autodesk MotionMaker integration boundaries.

Maya 2027's shipped ``SystemRegistry`` temporarily disables undo recording with
``stateWithoutFlush=False``.  Its exception path does not restore the previous
state, so a failed registry query can leave the whole Maya session recording no
new undo items.  Extended cannot patch that installed implementation; instead,
the instance-local integration preserves Maya's incoming recording state around
the stock entry points it invokes.

Maya 2027 also registers a blank undo item for otherwise read-only
``motionMaker(info=...)`` calls.  Those queries are used by Extended's native
clipboard status poll, so :func:`suspend_recording` contains only the
synchronous query itself.  It never spans an event-loop turn or a user edit.
"""

from __future__ import annotations

from contextlib import contextmanager

import maya.cmds as cmds


def recording_enabled() -> bool | None:
    """Return Maya's non-flushing undo-recording state when it is queryable."""

    try:
        return bool(cmds.undoInfo(query=True, stateWithoutFlush=True))
    except Exception:
        return None


def restore_recording_state(state: bool | None) -> None:
    """Restore *state* without flushing the user's existing undo queue."""

    if state is None:
        return
    current = recording_enabled()
    if current is None or current == state:
        return
    cmds.undoInfo(stateWithoutFlush=bool(state))


@contextmanager
def preserve_recording_state():
    """Contain undo-state leakage from a synchronous stock MotionMaker call."""

    state = recording_enabled()
    try:
        yield
    finally:
        restore_recording_state(state)


@contextmanager
def suspend_recording():
    """Temporarily suppress undo for one synchronous internal/query scope.

    Existing queue contents are retained via ``stateWithoutFlush`` and the
    exact incoming state is restored in ``finally``.  Callers must never hold
    this context across deferred work or wrap an authoring operation.
    """

    state = recording_enabled()
    if state:
        cmds.undoInfo(stateWithoutFlush=False)
    try:
        yield
    finally:
        restore_recording_state(state)
