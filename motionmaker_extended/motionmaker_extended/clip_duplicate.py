"""Duplicate authoring records and range-local Path keys, never generated output."""
from copy import deepcopy
import math

import maya.cmds as cmds

from . import authoring_batch, clip_manager as cm, pose_keys
from .timeline_relocation import _curves, curve_snapshot, _equivalent

CHUNK = 'MotionMaker Extended Duplicate Clip'

_PATH_COPY_VERIFICATION_GUIDANCE = """\


Check the Path key immediately before the destination range.
A non-stepped tangent there may affect the pasted boundary tangent.
Setting the preceding key to Step is recommended before duplicating.

请检查目标区间前面的 Path key。
如果该 key 的切线不是 Step，可能会影响复制片段的边界切线。
建议先将前一个 key 设置为 Step，再尝试 Duplicate。"""


def _path_copy_verification_error(curve):
    return cm.ClipManagerError(
        'Path key copy verification failed: '
        + curve
        + _PATH_COPY_VERIFICATION_GUIDANCE
    )


def _copy_snapshot_equivalent(expected, actual, first_time, last_time):
    """Compare a copied curve while excluding only outward boundary weights.

    On weighted curves Maya derives the first key's incoming weight and the
    last key's outgoing weight from neighbours outside the copied interval.
    Those two sides do not describe interpolation owned by the duplicate.
    Every other whole-curve and per-key field remains an exact relocation
    invariant under ``_equivalent``'s existing numeric tolerance.
    """
    expected = deepcopy(expected)
    actual = deepcopy(actual)
    found = {'first': [False, False], 'last': [False, False]}
    for snapshot_index, snapshot in enumerate((expected, actual)):
        for time, _value, _breakdown, tangent in snapshot['keys']:
            if math.isclose(time, first_time, abs_tol=1e-7, rel_tol=1e-10):
                tangent.pop('inWeight', None)
                found['first'][snapshot_index] = True
            if math.isclose(time, last_time, abs_tol=1e-7, rel_tol=1e-10):
                tangent.pop('outWeight', None)
                found['last'][snapshot_index] = True
    if not all(all(values) for values in found.values()):
        return False
    return _equivalent(expected, actual)


def duplicate_clip(manager, record_id, on_created=None, target_range=None, target_name=None):
    """One undoable copy using Add's allocator; occupied destinations are refused.

    on_created lets the table's ordinary focus changes join the same Undo chunk.
    The private API clipboard leaves Maya's normal animation clipboard alone.
    """
    manager.load()
    source = manager.get(record_id)
    resolved = manager.resolve(source)
    start, end = target_range or manager.next_available_range(
        resolved.generator, length=source.end_frame-source.start_frame+1)
    old = manager.timing(source)
    new = cm.clip_timing(start, end)
    delta = start-source.start_frame
    path = cm.path_for_generator(resolved.generator)
    curves = set()
    if path:
        # A shared Path can cross Character boundaries; time allocation alone
        # does not establish exclusive Path ownership.
        for other in manager.records:
            if other.record_id == source.record_id:
                continue
            other_path = cm.path_for_generator(manager.resolve(other).generator)
            if not other_path or cm.node_uuid(other_path) != cm.node_uuid(path):
                continue
            timing = manager.timing(other)
            for lo, hi in ((old.reserved_start, old.reserved_end),
                           (new.reserved_start, new.reserved_end)):
                if lo <= timing.reserved_end and hi >= timing.reserved_start:
                    raise cm.ClipManagerError('Shared Path managed range conflict: ' + other.name)
        for node in [path, *(cmds.listRelatives(path, shapes=True, fullPath=True) or [])]:
            curves.update(_curves(node))
    before = {c: curve_snapshot(c) for c in sorted(curves)}
    copies = {}
    for curve, snapshot in before.items():
        if any(new.reserved_start <= k[0] <= new.reserved_end for k in snapshot['keys']):
            raise cm.ClipManagerError(
                f'Path destination contains keys: {curve} [{new.reserved_start:g}, {new.reserved_end:g}]. '
                'Move or clear them before Duplicate.')
        keys = [k for k in snapshot['keys'] if old.reserved_start <= k[0] <= old.reserved_end]
        if keys:
            copies[curve] = keys
    names = {r.name for r in manager.records}
    if target_name is None:
        base = source.name + '_Copy'
        name = base
        index = 2
        while name in names:
            name = f'{base}{index}'
            index += 1
    else:
        name = str(target_name)
        if name in names:
            raise cm.ClipManagerError('Duplicate target name already exists: ' + name)
    plug = manager.metadata_node + '.' + cm.DATA_ATTR
    token = cmds.getAttr(plug)
    schema = cmds.getAttr(manager.metadata_node + '.' + cm.SCHEMA_ATTR)
    if not cmds.undoInfo(query=True, state=True):
        raise cm.ClipManagerError('Duplicate requires Maya Undo to be enabled.')
    if (cmds.referenceQuery(manager.metadata_node, isNodeReferenced=True)
            or any(cmds.lockNode(manager.metadata_node, query=True, lock=True))
            or cmds.getAttr(plug, lock=True)
            or cmds.getAttr(manager.metadata_node + '.' + cm.SCHEMA_ATTR, lock=True)):
        raise cm.ClipManagerError('Clip metadata is referenced or locked.')
    wrote = False
    cmds.undoInfo(openChunk=True, chunkName=CHUNK)
    try:
        # Guaranteed owned Undo item before add()'s multi-command save.
        cmds.setAttr(plug, token, type='string')
        wrote = True
        record = manager.add(name, resolved.generator, resolved.action_style, start, end)
        for curve, keys in copies.items():
            count = cmds.copyKey(curve, time=(old.reserved_start, old.reserved_end),
                                 option='keys', clipboard='api')
            if not count:
                raise cm.ClipManagerError('Could not copy Path keys: ' + curve)
            # copyKey retains the requested interval origin even for sparse keys.
            cmds.pasteKey(curve, time=(new.reserved_start,), option='merge', clipboard='api')
            # Native paste may turn the copied endpoints' inward tangents into
            # fixed. Restore their authored types, without materializing angles
            # or attempting to preserve Maya's recalculated interpolation.
            for key in (keys[0], keys[-1]):
                t = key[0]+delta
                cmds.keyTangent(curve, edit=True, time=(t,t),
                                inTangentType=key[3]['inTangentType'],
                                outTangentType=key[3]['outTangentType'])
            # Check actual stored keys only, never subframe interpolation.
            expected = deepcopy(before[curve])
            expected['keys'] += [(k[0]+delta, *k[1:]) for k in keys]
            expected['keys'].sort(key=lambda k: k[0])
            if not _copy_snapshot_equivalent(
                    expected, curve_snapshot(curve),
                    keys[0][0] + delta, keys[-1][0] + delta):
                raise _path_copy_verification_error(curve)
        # Exactly the same native Smart Copy -> Back/All-on-Path Smart Paste
        # route as the Clipboard row. Explicit anchors avoid changing the
        # user's visible current frame and keep each batch iteration's mutable
        # MotionMaker clipboard copy immediately adjacent to its paste.
        pose_keys.copy_poses(
            manager, source, current_time=source.start_frame
        )
        pose_keys.smart_paste(
            manager,
            record,
            placement=pose_keys.PLACEMENT_ALL_ON_PATH,
            current_time=record.start_frame,
        )
        if on_created:
            on_created(record)
    except Exception as error:
        cmds.undoInfo(closeChunk=True)
        if authoring_batch.active_transaction():
            # The outer batch owns rollback of all completed and current
            # iterations. Undoing this nested chunk would split the batch.
            raise
        if wrote:
            if cmds.undoInfo(query=True, undoName=True) != CHUNK:
                raise cm.ClipManagerError('Duplicate rollback blocked: Undo queue changed.') from error
            try:
                cmds.undo()
                manager.load()
                if (cmds.getAttr(plug) != token
                        or cmds.getAttr(manager.metadata_node + '.' + cm.SCHEMA_ATTR) != schema
                        or any(not _equivalent(s, curve_snapshot(c)) for c, s in before.items())):
                    raise RuntimeError('Restored data differs from snapshot')
            except Exception as rollback_error:
                raise cm.ClipManagerError('Duplicate rollback failed; recover the scene before editing.') from rollback_error
        raise
    else:
        cmds.undoInfo(closeChunk=True)
    return record
