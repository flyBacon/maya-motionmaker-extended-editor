"""Duplicate authoring records and range-local Path keys, never generated output."""
from copy import deepcopy
from dataclasses import dataclass
import math

import maya.cmds as cmds

from . import authoring_batch, clip_manager as cm, pose_keys
from .timeline_relocation import _curves, curve_snapshot, _equivalent

CHUNK = 'MotionMaker Extended Duplicate Clip'
_AUTO_DERIVED_TANGENTS = frozenset(('auto', 'clamped', 'plateau'))
_TANGENT_FIELDS = (
    'inTangentType', 'outTangentType', 'inAngle', 'outAngle',
    'inWeight', 'outWeight', 'lock', 'weightLock',
)


@dataclass(frozen=True)
class _BoundaryTangent:
    curve: str
    time: float
    side: str
    owners: tuple[str, ...]
    state: dict
    weighted: bool


def _path_copy_verification_error(curve):
    return cm.ClipManagerError(
        'Path key copy verification failed: ' + curve
    )


def _boundary_preservation_error(curve, boundary, detail=''):
    side = 'incoming' if boundary.side == 'in' else 'outgoing'
    message = (
        'Duplicate would modify neighbouring managed Path animation, and the '
        f'automatic boundary tangent could not be safely preserved: {curve} '
        f'frame {boundary.time:g} ({side}).'
    )
    return cm.ClipManagerError(message + (f' {detail}' if detail else ''))


def _tangent_state(curve, time):
    result = {}
    for field in _TANGENT_FIELDS:
        values = cmds.keyTangent(
            curve, query=True, time=(time, time), **{field: True}
        ) or []
        if len(values) != 1:
            raise cm.ClipManagerError(
                f'Could not resolve Path tangent at {curve} frame {time:g}.'
            )
        result[field] = values[0]
    return result


def _close(first, second):
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return math.isclose(first, second, abs_tol=1e-7, rel_tol=1e-10)
    return first == second


def _managed_boundary_tangents(curve, snapshot, timing, managed_ranges):
    keys = tuple(snapshot['keys'])
    previous = [key for key in keys if key[0] < timing.reserved_start]
    following = [key for key in keys if key[0] > timing.reserved_end]
    candidates = []
    for key, side in (
        (previous[-1] if previous else None, 'in'),
        (following[0] if following else None, 'out'),
    ):
        if key is None:
            continue
        time = float(key[0])
        owners = tuple(
            record_id
            for start, end, record_id in managed_ranges
            if start - 1e-7 <= time <= end + 1e-7
        )
        if not owners:
            continue
        state = _tangent_state(curve, time)
        if state[side + 'TangentType'] not in _AUTO_DERIVED_TANGENTS:
            continue
        candidates.append(
            _BoundaryTangent(
                curve=curve,
                time=time,
                side=side,
                owners=owners,
                state=state,
                weighted=bool(snapshot['weighted'][0]),
            )
        )
    return tuple(candidates)


def _boundary_side_changed(boundary):
    current = _tangent_state(boundary.curve, boundary.time)
    prefix = boundary.side
    if current[prefix + 'TangentType'] != boundary.state[prefix + 'TangentType']:
        return True
    if not _close(current[prefix + 'Angle'], boundary.state[prefix + 'Angle']):
        return True
    return bool(
        boundary.weighted
        and not _close(
            current[prefix + 'Weight'], boundary.state[prefix + 'Weight']
        )
    )


def _materialize_boundary_tangent(boundary):
    """Freeze one managed Auto side while preserving its current curve shape."""

    curve, time, side = boundary.curve, boundary.time, boundary.side
    before = boundary.state
    opposite = 'out' if side == 'in' else 'in'
    if before['lock']:
        cmds.keyTangent(curve, edit=True, time=(time, time), lock=False)
    kwargs = {
        side + 'TangentType': 'fixed',
        side + 'Angle': before[side + 'Angle'],
    }
    if boundary.weighted:
        kwargs[side + 'Weight'] = before[side + 'Weight']
    cmds.keyTangent(curve, edit=True, time=(time, time), **kwargs)
    if before['lock']:
        cmds.keyTangent(curve, edit=True, time=(time, time), lock=True)
    # Never redundantly write weightLock: Maya does not reliably round-trip
    # that no-op through Undo on weighted curves.
    after = _tangent_state(curve, time)

    def materialized_close(first, second):
        # keyTangent writes handle components through Maya's native float
        # storage. Keep this tolerance local to the explicit Auto->Fixed write;
        # the final whole-curve verifier retains its existing strict tolerance.
        return math.isclose(
            float(first), float(second), abs_tol=1e-6, rel_tol=1e-7
        )

    def valid_shape(candidate, expected_lock):
        valid = (
            candidate[side + 'TangentType'] == 'fixed'
            and materialized_close(
                candidate[side + 'Angle'], before[side + 'Angle']
            )
            and (not boundary.weighted or materialized_close(
                candidate[side + 'Weight'], before[side + 'Weight']
            ))
            and candidate['lock'] == expected_lock
            and candidate['weightLock'] == before['weightLock']
        )
        for field in ('TangentType', 'Angle', 'Weight'):
            if not _close(candidate[opposite + field], before[opposite + field]):
                valid = False
        return valid

    if not valid_shape(after, before['lock']):
        raise _boundary_preservation_error(
            curve, boundary, 'Single-side Fixed materialization changed other tangent data.'
        )


def _paste_path_keys(curve, keys, old, new, delta):
    count = cmds.copyKey(
        curve,
        time=(old.reserved_start, old.reserved_end),
        option='keys',
        clipboard='api',
    )
    if not count:
        raise cm.ClipManagerError('Could not copy Path keys: ' + curve)
    cmds.pasteKey(
        curve, time=(new.reserved_start,), option='merge', clipboard='api'
    )
    # Native paste may turn the copied endpoints' inward tangents into fixed.
    # Restore their authored types without materializing derived angles.
    for key in (keys[0], keys[-1]):
        time = key[0] + delta
        cmds.keyTangent(
            curve,
            edit=True,
            time=(time, time),
            inTangentType=key[3]['inTangentType'],
            outTangentType=key[3]['outTangentType'],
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
    managed_path_ranges = []
    if path:
        # A shared Path can cross Character boundaries; time allocation alone
        # does not establish exclusive Path ownership.
        for other in manager.records:
            other_path = cm.path_for_generator(manager.resolve(other).generator)
            if not other_path or cm.node_uuid(other_path) != cm.node_uuid(path):
                continue
            timing = manager.timing(other)
            managed_path_ranges.append(
                (timing.reserved_start, timing.reserved_end, other.record_id)
            )
            if other.record_id == source.record_id:
                continue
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
            boundaries = _managed_boundary_tangents(
                curve, before[curve], new, managed_path_ranges
            )
            # First use the native paste itself as the reliable topology probe.
            # If a managed neighbour's Auto side changes, remove only the keys
            # just added to the preflighted-empty target, verify exact recovery,
            # materialize the original side, then perform the final native paste.
            _paste_path_keys(curve, keys, old, new, delta)
            changed = tuple(
                boundary for boundary in boundaries
                if _boundary_side_changed(boundary)
            )
            expected_base = before[curve]
            if changed:
                cmds.cutKey(
                    curve,
                    time=(new.reserved_start, new.reserved_end),
                    clear=True,
                )
                if not _equivalent(before[curve], curve_snapshot(curve)):
                    raise _boundary_preservation_error(
                        curve,
                        changed[0],
                        'The native paste probe did not restore cleanly.',
                    )
                for boundary in changed:
                    _materialize_boundary_tangent(boundary)
                expected_base = curve_snapshot(curve)
                keys = [
                    key for key in expected_base['keys']
                    if old.reserved_start <= key[0] <= old.reserved_end
                ]
                _paste_path_keys(curve, keys, old, new, delta)
            # Check actual stored keys only, never subframe interpolation.
            expected = deepcopy(expected_base)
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
