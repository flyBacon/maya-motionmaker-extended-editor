"""Small, scene-safe Path Locator authoring policies for the Extended Editor."""

from __future__ import annotations

from dataclasses import dataclass
import math

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import clip_manager, motion_trails


NON_KEYABLE_CHANNELS = (
    "rotateX",
    "rotateY",
    "rotateZ",
    "scaleX",
    "scaleY",
    "scaleZ",
    "visibility",
)

MIRROR_CHUNK = "MotionMaker Extended Mirror Path"
MIRROR_AXES = ("Z", "X")


class PathMirrorError(clip_manager.ClipManagerError):
    pass


@dataclass(frozen=True)
class PathMirrorResult:
    path: str
    axis: str
    start: float
    end: float
    channels: tuple[str, ...]
    key_count: int


@dataclass(frozen=True)
class PathClearResult:
    path: str
    start: float
    end: float
    curve_count: int
    removed_key_count: int


def mirror_clip_path(manager, record_or_id, axis="Z") -> PathMirrorResult:
    """Mirror current Clip Path keys in-place with one native Undo chunk.

    ``orientation`` is MotionMaker's signed path-direction offset, so reflection
    across either world axis reverses its sign along with the perpendicular
    translation channel. Alignment, speed and all other scalar authoring data
    remain untouched.
    """

    axis = str(axis).upper()
    if axis not in MIRROR_AXES:
        raise PathMirrorError("Mirror axis must be Z or X.")
    manager.load()
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    path = clip_manager.path_for_generator(resolved.generator)
    if not path:
        raise PathMirrorError(f'Clip "{record.name}" has no connected Path Locator.')
    path = motion_trails.require_path(path)
    timing = manager.timing(record)
    _assert_path_range_ownership(manager, record, path, timing)

    translation = "translateX" if axis == "Z" else "translateZ"
    targets = [(path, translation)]
    path_shapes = [
        node for node in (cmds.listRelatives(path, shapes=True, fullPath=True) or [])
        if cmds.nodeType(node) == "momaPathLocator"
    ]
    if len(path_shapes) != 1:
        raise PathMirrorError("Path Locator shape ownership is ambiguous: " + path)
    targets.append((path_shapes[0], "orientation"))

    from .timeline_relocation import _curves, curve_snapshot, _equivalent

    affected = []
    for node, channel in targets:
        curves = _curves(node, (channel,))
        if len(curves) > 1:
            raise PathMirrorError("Animated channel ownership is ambiguous: " + node + "." + channel)
        if not curves:
            continue
        curve = next(iter(curves))
        times = cmds.keyframe(
            curve,
            query=True,
            time=(timing.reserved_start, timing.reserved_end),
            timeChange=True,
        ) or []
        if times:
            affected.append((curve, node + "." + channel, len(times)))
    if not affected:
        raise PathMirrorError(
            f'No mirrorable Path keys in Clip context '
            f'{timing.reserved_start:g}–{timing.reserved_end:g}.'
        )
    if not cmds.undoInfo(query=True, state=True):
        raise PathMirrorError("Mirror Path requires Maya Undo to be enabled.")

    before = {curve: curve_snapshot(curve) for curve, _plug, _count in affected}
    wrote = False
    chunk_open = False
    try:
        cmds.undoInfo(openChunk=True, chunkName=MIRROR_CHUNK)
        chunk_open = True
        for curve, _plug, _count in affected:
            cmds.scaleKey(
                curve,
                time=(timing.reserved_start, timing.reserved_end),
                valueScale=-1.0,
                valuePivot=0.0,
            )
            wrote = True
        for curve, _plug, _count in affected:
            after = curve_snapshot(curve)
            if not _mirror_snapshot_valid(
                before[curve], after, timing.reserved_start, timing.reserved_end, _equivalent
            ):
                raise PathMirrorError("Native Path mirror verification failed: " + curve)
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
    except Exception as error:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
        if not wrote:
            raise
        if cmds.undoInfo(query=True, undoName=True) != MIRROR_CHUNK:
            raise PathMirrorError("Mirror Path rollback blocked: Undo queue changed.") from error
        try:
            cmds.undo()
            if any(
                not _equivalent(snapshot, curve_snapshot(curve))
                for curve, snapshot in before.items()
            ):
                raise RuntimeError("Restored Path data differs from snapshot")
        except Exception as rollback_error:
            raise PathMirrorError(
                "Mirror Path rollback failed; recover the scene before editing."
            ) from rollback_error
        raise

    return PathMirrorResult(
        path=path,
        axis=axis,
        start=timing.reserved_start,
        end=timing.reserved_end,
        channels=tuple(plug for _curve, plug, _count in affected),
        key_count=sum(count for _curve, _plug, count in affected),
    )


def clear_clip_path_keys(manager, record_or_id) -> PathClearResult:
    """Clear direct Path keys in one Clip context without tangent fidelity checks.

    The caller owns the Undo transaction. This helper validates only the data
    Delete owns: target keys disappear, while outside key times and values stay
    in place. Maya may legitimately recalculate outward tangent metadata after
    the interval is removed.
    """

    record = (
        manager.get(record_or_id)
        if isinstance(record_or_id, str)
        else record_or_id
    )
    resolved = manager.resolve(record)
    path = clip_manager.path_for_generator(resolved.generator)
    if not path:
        raise PathMirrorError(f'Clip "{record.name}" has no connected Path Locator.')
    path = motion_trails.require_path(path)
    timing = manager.timing(record)
    _assert_path_range_ownership(manager, record, path, timing)

    from .timeline_relocation import _curves

    curves = set()
    for node in [
        path,
        *(cmds.listRelatives(path, shapes=True, fullPath=True) or []),
    ]:
        curves.update(_curves(node))
    outside = {}
    removed = 0
    for curve in sorted(curves):
        times = cmds.keyframe(curve, query=True, timeChange=True) or []
        values = cmds.keyframe(curve, query=True, valueChange=True) or []
        outside[curve] = tuple(
            (float(time), float(value))
            for time, value in zip(times, values)
            if not timing.reserved_start <= float(time) <= timing.reserved_end
        )
        removed += sum(
            timing.reserved_start <= float(time) <= timing.reserved_end
            for time in times
        )

    for curve in sorted(curves):
        cmds.cutKey(
            curve,
            time=(timing.reserved_start, timing.reserved_end),
            clear=True,
        )

    for curve, expected in outside.items():
        times = cmds.keyframe(curve, query=True, timeChange=True) or []
        values = cmds.keyframe(curve, query=True, valueChange=True) or []
        actual = tuple((float(time), float(value)) for time, value in zip(times, values))
        if len(actual) != len(expected) or any(
            not math.isclose(old_time, new_time, abs_tol=1.0e-7, rel_tol=1.0e-10)
            or not math.isclose(old_value, new_value, abs_tol=1.0e-7, rel_tol=1.0e-10)
            for (old_time, old_value), (new_time, new_value) in zip(expected, actual)
        ):
            raise PathMirrorError("Path key cleanup changed keys outside Clip range: " + curve)

    return PathClearResult(
        path=path,
        start=timing.reserved_start,
        end=timing.reserved_end,
        curve_count=len(curves),
        removed_key_count=int(removed),
    )


def _assert_path_range_ownership(manager, record, path, timing):
    target_uuid = clip_manager.node_uuid(path)
    for other in manager.records:
        if other.record_id == record.record_id:
            continue
        try:
            other_path = clip_manager.path_for_generator(manager.resolve(other).generator)
        except Exception:
            continue
        if not other_path or clip_manager.node_uuid(other_path) != target_uuid:
            continue
        other_timing = manager.timing(other)
        if (
            timing.reserved_start <= other_timing.reserved_end
            and timing.reserved_end >= other_timing.reserved_start
        ):
            raise PathMirrorError(
                "Shared Path managed range conflict: " + other.name
            )


def _mirror_snapshot_valid(before, after, start, end, equivalent):
    if any(not equivalent(before[field], after[field]) for field in ("weighted", "pre", "post", "uuid")):
        return False
    if len(before["keys"]) != len(after["keys"]):
        return False
    for old, new in zip(before["keys"], after["keys"]):
        time, value, breakdown, tangent = old
        new_time, new_value, new_breakdown, new_tangent = new
        if not equivalent(time, new_time):
            return False
        inside = start <= time <= end
        if not equivalent(-value if inside else value, new_value):
            return False
        if not inside:
            if not equivalent(old, new):
                return False
            continue
        if breakdown != new_breakdown:
            return False
        for field in (
            "inTangentType", "outTangentType", "inWeight", "outWeight", "lock", "weightLock"
        ):
            if not equivalent(tangent[field], new_tangent[field]):
                return False
        # Fixed tangent angles encode slope direction and should reflect in sign.
        for side in ("in", "out"):
            field = side + "Angle"
            if field in tangent and not math.isclose(
                -float(tangent[field]),
                float(new_tangent.get(field, float("nan"))),
                abs_tol=1.0e-7,
                rel_tol=1.0e-10,
            ):
                return False
    return True


def configure_created_path(path: str) -> str:
    """Make non-trajectory channels non-keyable without locking them."""

    path = motion_trails.require_path(path)
    for attribute in NON_KEYABLE_CHANNELS:
        plug = f"{path}.{attribute}"
        if not cmds.objExists(plug):
            continue
        try:
            cmds.setAttr(plug, keyable=False)
            cmds.setAttr(plug, channelBox=False)
        except Exception:
            # Referenced/locked custom Paths remain usable; creation should not
            # be rolled back merely because Maya refuses a channel UI policy.
            pass
    return path


def show_only_path(path: str, character: str = "") -> list[str]:
    """Show ``path`` and hide the other Generator Paths on its Character.

    The operation never touches Paths owned by a different Character and never
    disconnects or unlocks an incoming visibility connection.
    """

    path = motion_trails.require_path(path)
    character = _character(character) or _character_for_path(path)
    if not character:
        return [path]

    paths = []
    for generator in cmds.listRelatives(
        character, children=True, fullPath=True, type="momaGenerator"
    ) or []:
        try:
            candidate = generator_interface.NodeInterface(generator).getPathControl()
            candidate = motion_trails.require_path(candidate) if candidate else ""
        except Exception:
            candidate = ""
        if candidate and candidate not in paths:
            paths.append(candidate)

    target_uuid = _uuid(path)
    for candidate in paths:
        plug = f"{candidate}.visibility"
        if not cmds.objExists(plug):
            continue
        visible = _uuid(candidate) == target_uuid
        try:
            cmds.setAttr(plug, bool(visible))
        except Exception:
            # A user-authored incoming connection wins over this view policy.
            pass
    return paths


def hide_character_paths(character: str) -> list[str]:
    """Hide only Generator-owned Paths for one Character in Root Motion Mode."""

    character = _character(character)
    if not character:
        return []
    paths = []
    for generator in cmds.listRelatives(
        character, children=True, fullPath=True, type="momaGenerator"
    ) or []:
        try:
            path = generator_interface.NodeInterface(generator).getPathControl()
            path = motion_trails.require_path(path) if path else ""
        except Exception:
            path = ""
        if not path or path in paths:
            continue
        paths.append(path)
        try:
            cmds.setAttr(path + ".visibility", False)
        except Exception:
            pass
    return paths


def _character(value: str) -> str:
    matches = cmds.ls(value, long=True) or [] if value else []
    if matches and cmds.nodeType(matches[0]) == "momaCharacter":
        return matches[0]
    return ""


def _character_for_path(path: str) -> str:
    target_uuid = _uuid(path)
    owners = {}
    for generator in cmds.ls(type="momaGenerator", long=True) or []:
        try:
            candidate = generator_interface.NodeInterface(generator).getPathControl()
            candidate = motion_trails.require_path(candidate) if candidate else ""
        except Exception:
            continue
        if not candidate or _uuid(candidate) != target_uuid:
            continue
        parents = cmds.listRelatives(
            generator, parent=True, fullPath=True, type="momaCharacter"
        ) or []
        if parents:
            owners[_uuid(parents[0])] = parents[0]
    return next(iter(owners.values())) if len(owners) == 1 else ""


def _uuid(node: str) -> str:
    values = cmds.ls(node, uuid=True) or []
    return values[0] if values else ""
