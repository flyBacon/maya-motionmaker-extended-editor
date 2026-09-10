"""Independent Extended-owned Path and Root Motion Trails.

Creation and range updates use Maya's native ``snapshot`` command. Ownership is
identified by Extended markers plus dedicated owner message connections.
Older scenes containing one Path trail per Path are consolidated when the Path
trail is next focused; the Root trail is an independent graph retargeted among
persistent Clip Guides.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

import maya.cmds as cmds


MOTION_TRAIL_NODE_TYPE = "motionTrail"
MOTION_TRAIL_SHAPE_TYPE = "motionTrailShape"
PATH_SHAPE_NODE_TYPE = "momaPathLocator"
MARKER_ATTR = "motionMakerExtendedPathMotionTrail"
OWNER_ATTR = "motionMakerExtendedPath"
CANONICAL_HANDLE_RE = re.compile(r"^extendedMotionTrail\d*$")
ROOT_MARKER_ATTR = "motionMakerExtendedRootMotionTrail"
ROOT_OWNER_ATTR = "motionMakerExtendedRootMotionGuide"
ROOT_CANONICAL_HANDLE_RE = re.compile(r"^extendedRootMotionTrail\d*$")


class MotionTrailError(RuntimeError):
    """Raised when an Extended Path Motion Trail cannot be managed safely."""


@dataclass(frozen=True)
class PathMotionTrail:
    path: str
    node: str
    handle: str
    shape: str


@dataclass(frozen=True)
class RootMotionTrail:
    guide: str
    node: str
    handle: str
    shape: str


def create_path_motion_trail(
    path: str,
    start_time: float | None = None,
    end_time: float | None = None,
) -> PathMotionTrail:
    """Create/retarget the scene's one Extended-owned trail to ``path``."""

    path = require_path(path)
    _cleanup_orphan_extended_handles()
    start = float(
        cmds.playbackOptions(query=True, minTime=True)
        if start_time is None
        else start_time
    )
    end = float(
        cmds.playbackOptions(query=True, maxTime=True)
        if end_time is None
        else end_time
    )
    if start > end:
        raise MotionTrailError(f"Motion Trail start exceeds end: {start} > {end}")

    existing = find_extended_motion_trails()
    matching = [item for item in existing if _same_node(item.path, path)]
    if matching:
        keeper = matching[0]
        _delete_extended_trails(item for item in existing if item.node != keeper.node)
        cmds.snapshot(keeper.node, edit=True, startTime=start, endTime=end)
        setup = _rename_setup(_trail_setup(path, keeper.node))
        _organize_setup(setup)
        return setup

    # Maya has no supported snapshot flag for changing the sampled object.
    # Rebuilding only our marked graph is the safe native retarget operation.
    _delete_extended_trails(existing)

    results = cmds.snapshot(
        path,
        motionTrail=True,
        increment=1.0,
        startTime=start,
        endTime=end,
        offsetParentMatrix=True,
    ) or []
    node = next(
        (
            _long_name(item)
            for item in results
            if cmds.objExists(item) and cmds.nodeType(item) == MOTION_TRAIL_NODE_TYPE
        ),
        "",
    )
    if not node:
        raise MotionTrailError(f"Maya did not create a motionTrail node for {path}.")

    setup = None
    try:
        if not cmds.attributeQuery(MARKER_ATTR, node=node, exists=True):
            cmds.addAttr(node, longName=MARKER_ATTR, attributeType="bool")
        if not cmds.attributeQuery(OWNER_ATTR, node=node, exists=True):
            cmds.addAttr(node, longName=OWNER_ATTR, attributeType="message")
        cmds.setAttr(f"{node}.{MARKER_ATTR}", True)
        if not cmds.isConnected(f"{path}.message", f"{node}.{OWNER_ATTR}"):
            cmds.connectAttr(f"{path}.message", f"{node}.{OWNER_ATTR}", force=True)
        setup = _trail_setup(path, node)
        if not setup.handle or not setup.shape:
            raise MotionTrailError(f"Incomplete Motion Trail graph created for {path}.")
        setup = _rename_setup(setup)
    except Exception:
        # Maya may leave the handle/shape behind when only the computation node
        # is deleted, so rollback the complete native setup explicitly.
        if setup is not None:
            _delete_trail_setup(setup)
        elif cmds.objExists(node):
            cmds.delete(node)
            _cleanup_orphan_extended_handles()
        raise
    _organize_setup(setup)
    return setup


def set_extended_motion_trail_visibility(visible: bool) -> list[PathMotionTrail]:
    """Show/hide only the Extended-owned trail without changing its graph."""

    trails = find_extended_motion_trails()
    for setup in trails:
        if setup.handle and cmds.objExists(setup.handle + ".visibility"):
            if bool(cmds.getAttr(setup.handle + ".visibility")) != bool(visible):
                cmds.setAttr(setup.handle + ".visibility", bool(visible))
    return trails


def extended_motion_trail_visible(default: bool = True) -> bool:
    """Return the current owned trail visibility, or ``default`` if absent."""

    trails = find_extended_motion_trails()
    if not trails:
        return bool(default)
    handle = trails[0].handle
    if not handle or not cmds.objExists(handle + ".visibility"):
        return bool(default)
    return bool(cmds.getAttr(handle + ".visibility"))


def find_path_motion_trails(path: str) -> list[PathMotionTrail]:
    """Return the active Extended trail only when it currently owns ``path``."""

    path = require_path(path)
    candidates = cmds.listConnections(
        f"{path}.message",
        source=False,
        destination=True,
        type=MOTION_TRAIL_NODE_TYPE,
    ) or []
    result = []
    for node in candidates:
        node = _long_name(node)
        if not _is_extended_owned_by(node, path):
            continue
        setup = _trail_setup(path, node)
        if setup.handle and setup.shape:
            result.append(setup)
    return _unique_setups(result)


def find_extended_motion_trails() -> list[PathMotionTrail]:
    """Return every valid marked trail, including legacy per-Path graphs."""

    result = []
    for node in cmds.ls(type=MOTION_TRAIL_NODE_TYPE, long=True) or []:
        if not _is_extended_node(node):
            continue
        owners = cmds.listConnections(
            f"{node}.{OWNER_ATTR}", source=True, destination=False
        ) or []
        if len(owners) != 1:
            continue
        try:
            path = require_path(owners[0])
        except MotionTrailError:
            continue
        setup = _trail_setup(path, node)
        if setup.handle and setup.shape:
            result.append(setup)
    return _unique_setups(result)


def update_path_motion_trails(
    path: str,
    start_time: float,
    end_time: float,
) -> list[PathMotionTrail]:
    """Ensure/retarget the Extended trail and match its context range."""

    path = require_path(path)
    start = float(start_time)
    end = float(end_time)
    if start > end:
        raise MotionTrailError(f"Motion Trail start exceeds end: {start} > {end}")
    visible = extended_motion_trail_visible(default=True)
    trails = [create_path_motion_trail(path, start, end)]
    set_extended_motion_trail_visibility(visible)
    try:
        cmds.dgdirty(trails[0].node)
    except Exception:
        pass
    if trails and not cmds.about(batch=True):
        cmds.refresh(force=True)
    return trails


def create_root_motion_trail(
    guide: str,
    start_time: float,
    end_time: float,
) -> RootMotionTrail:
    """Create/retarget the one independent Extended trail to a Root Guide."""

    guide = _require_root_guide(guide)
    start = float(start_time)
    end = float(end_time)
    if start > end:
        raise MotionTrailError(f"Root Motion Trail start exceeds end: {start} > {end}")
    existing = find_root_motion_trails()
    matching = [item for item in existing if _same_node(item.guide, guide)]
    if matching:
        keeper = matching[0]
        _delete_root_trails(item for item in existing if item.node != keeper.node)
        cmds.snapshot(keeper.node, edit=True, startTime=start, endTime=end)
        setup = _rename_root_setup(_root_trail_setup(guide, keeper.node))
        _organize_setup(setup)
        return setup
    _delete_root_trails(existing)
    _cleanup_orphan_root_handles()
    results = cmds.snapshot(
        guide,
        motionTrail=True,
        increment=1.0,
        startTime=start,
        endTime=end,
        offsetParentMatrix=True,
    ) or []
    node = next(
        (
            _long_name(item)
            for item in results
            if cmds.objExists(item) and cmds.nodeType(item) == MOTION_TRAIL_NODE_TYPE
        ),
        "",
    )
    if not node:
        raise MotionTrailError(f"Maya did not create a Root Motion Trail for {guide}.")
    setup = None
    try:
        if not cmds.attributeQuery(ROOT_MARKER_ATTR, node=node, exists=True):
            cmds.addAttr(node, longName=ROOT_MARKER_ATTR, attributeType="bool")
        if not cmds.attributeQuery(ROOT_OWNER_ATTR, node=node, exists=True):
            cmds.addAttr(node, longName=ROOT_OWNER_ATTR, attributeType="message")
        cmds.setAttr(f"{node}.{ROOT_MARKER_ATTR}", True)
        cmds.connectAttr(guide + ".message", f"{node}.{ROOT_OWNER_ATTR}", force=True)
        setup = _root_trail_setup(guide, node)
        if not setup.handle or not setup.shape:
            raise MotionTrailError(f"Incomplete Root Motion Trail graph for {guide}.")
        setup = _rename_root_setup(setup)
        _organize_setup(setup)
        return setup
    except Exception:
        if setup is not None:
            _delete_root_setup(setup)
        elif cmds.objExists(node):
            cmds.delete(node)
            _cleanup_orphan_root_handles()
        raise


def find_root_motion_trails(guide: str = "") -> list[RootMotionTrail]:
    result = []
    target = _long_name(guide) if guide else ""
    for node in cmds.ls(type=MOTION_TRAIL_NODE_TYPE, long=True) or []:
        if not _is_root_trail_node(node):
            continue
        owners = cmds.listConnections(
            f"{node}.{ROOT_OWNER_ATTR}", source=True, destination=False
        ) or []
        if len(owners) != 1:
            continue
        owner = _long_name(owners[0])
        if target and not _same_node(owner, target):
            continue
        setup = _root_trail_setup(owner, node)
        if setup.handle and setup.shape:
            result.append(setup)
    unique = []
    seen = set()
    for item in result:
        if item.node not in seen:
            seen.add(item.node)
            unique.append(item)
    return unique


def update_root_motion_trail(
    guide: str,
    start_time: float,
    end_time: float,
    visible=True,
) -> RootMotionTrail:
    setup = create_root_motion_trail(guide, start_time, end_time)
    set_root_motion_trail_visibility(visible)
    try:
        cmds.dgdirty(setup.node)
    except Exception:
        pass
    if not cmds.about(batch=True):
        cmds.refresh(force=True)
    return setup


def set_root_motion_trail_visibility(visible: bool) -> list[RootMotionTrail]:
    trails = find_root_motion_trails()
    for setup in trails:
        if setup.handle and cmds.objExists(setup.handle + ".visibility"):
            if bool(cmds.getAttr(setup.handle + ".visibility")) != bool(visible):
                cmds.setAttr(setup.handle + ".visibility", bool(visible))
    return trails


def delete_root_motion_trails(guide: str = "") -> int:
    trails = find_root_motion_trails(guide)
    count = len(trails)
    _delete_root_trails(trails)
    return count


def require_path(path: str) -> str:
    """Return a long Path transform name or raise."""

    matches = cmds.ls(path, long=True) or []
    if not matches:
        raise MotionTrailError(f"Path Locator does not exist: {path}")
    node = matches[0]
    if cmds.nodeType(node) == PATH_SHAPE_NODE_TYPE:
        parents = cmds.listRelatives(node, parent=True, path=True) or []
        node = parents[0] if parents else ""
    shapes = cmds.listRelatives(node, shapes=True, path=True) or []
    if not node or not any(cmds.nodeType(shape) == PATH_SHAPE_NODE_TYPE for shape in shapes):
        raise MotionTrailError(f"Not a MotionMaker Path Locator: {path}")
    return _long_name(node)


def _require_root_guide(guide: str) -> str:
    from . import root_guide

    try:
        return root_guide.require_guide(guide)
    except Exception as exc:
        raise MotionTrailError(str(exc)) from exc


def _is_extended_owned_by(node: str, path: str) -> bool:
    if not _is_extended_node(node):
        return False
    owners = cmds.listConnections(
        f"{node}.{OWNER_ATTR}", source=True, destination=False
    ) or []
    target = _long_name(path)
    return any(_long_name(owner) == target for owner in owners)


def _is_extended_node(node: str) -> bool:
    if not node or not cmds.objExists(node) or cmds.nodeType(node) != MOTION_TRAIL_NODE_TYPE:
        return False
    if not cmds.attributeQuery(MARKER_ATTR, node=node, exists=True):
        return False
    if not cmds.attributeQuery(OWNER_ATTR, node=node, exists=True):
        return False
    try:
        return bool(cmds.getAttr(f"{node}.{MARKER_ATTR}"))
    except Exception:
        return False


def _is_root_trail_node(node: str) -> bool:
    if not node or not cmds.objExists(node) or cmds.nodeType(node) != MOTION_TRAIL_NODE_TYPE:
        return False
    for attr in (ROOT_MARKER_ATTR, ROOT_OWNER_ATTR):
        if not cmds.attributeQuery(attr, node=node, exists=True):
            return False
    try:
        return bool(cmds.getAttr(f"{node}.{ROOT_MARKER_ATTR}"))
    except Exception:
        return False


def _trail_setup(path: str, node: str) -> PathMotionTrail:
    shape_plugs = cmds.listConnections(
        f"{node}.localPosition",
        source=False,
        destination=True,
        type=MOTION_TRAIL_SHAPE_TYPE,
        plugs=True,
    ) or []
    shape = _long_name(shape_plugs[0].split(".", 1)[0]) if shape_plugs else ""
    parents = cmds.listRelatives(shape, parent=True, path=True) or [] if shape else []
    handle = _long_name(parents[0]) if parents else ""
    return PathMotionTrail(_long_name(path), _long_name(node), handle, shape)


def _rename_setup(setup: PathMotionTrail) -> PathMotionTrail:
    handle = cmds.rename(setup.handle, "extendedMotionTrail")
    node = cmds.rename(setup.node, "extendedMotionTrailNode")
    return _trail_setup(setup.path, node)


def _root_trail_setup(guide: str, node: str) -> RootMotionTrail:
    shape_plugs = cmds.listConnections(
        f"{node}.localPosition",
        source=False,
        destination=True,
        type=MOTION_TRAIL_SHAPE_TYPE,
        plugs=True,
    ) or []
    shape = _long_name(shape_plugs[0].split(".", 1)[0]) if shape_plugs else ""
    parents = cmds.listRelatives(shape, parent=True, path=True) or [] if shape else []
    handle = _long_name(parents[0]) if parents else ""
    return RootMotionTrail(_long_name(guide), _long_name(node), handle, shape)


def _rename_root_setup(setup: RootMotionTrail) -> RootMotionTrail:
    cmds.rename(setup.handle, "extendedRootMotionTrail")
    node = cmds.rename(setup.node, "extendedRootMotionTrailNode")
    return _root_trail_setup(setup.guide, node)


def _delete_extended_trails(values) -> None:
    for setup in list(values):
        if setup.node and cmds.objExists(setup.node) and _is_extended_node(setup.node):
            _delete_trail_setup(setup)
    _cleanup_orphan_extended_handles()


def _delete_trail_setup(setup: PathMotionTrail) -> None:
    """Delete both halves of Maya's snapshot graph without touching its Path."""

    targets = []
    for node in (setup.handle, setup.node):
        if node and cmds.objExists(node) and node not in targets:
            targets.append(node)
    if targets:
        cmds.delete(targets)


def _delete_root_trails(values) -> None:
    for setup in list(values):
        if setup.node and cmds.objExists(setup.node) and _is_root_trail_node(setup.node):
            _delete_root_setup(setup)
    _cleanup_orphan_root_handles()


def _delete_root_setup(setup: RootMotionTrail) -> None:
    targets = []
    for node in (setup.handle, setup.node):
        if node and cmds.objExists(node) and node not in targets:
            targets.append(node)
    if targets:
        cmds.delete(targets)


def _cleanup_orphan_extended_handles() -> None:
    """Remove handles leaked by 0.9.0's node-only retarget deletion.

    Cleanup is deliberately narrow: canonical Extended name, motionTrailShape
    child, and no remaining motionTrail computation-node input. A connected
    user/native trail is never removed merely because its name happens to match.
    """

    for shape in cmds.ls(type=MOTION_TRAIL_SHAPE_TYPE, long=True) or []:
        parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        if not parents:
            continue
        handle = parents[0]
        short_name = handle.rsplit("|", 1)[-1].split(":")[-1]
        if not CANONICAL_HANDLE_RE.fullmatch(short_name):
            continue
        sources = cmds.listConnections(
            shape,
            source=True,
            destination=False,
            type=MOTION_TRAIL_NODE_TYPE,
        ) or []
        if not sources and cmds.objExists(handle):
            cmds.delete(handle)


def _cleanup_orphan_root_handles() -> None:
    for shape in cmds.ls(type=MOTION_TRAIL_SHAPE_TYPE, long=True) or []:
        parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        if not parents:
            continue
        handle = parents[0]
        short_name = handle.rsplit("|", 1)[-1].split(":")[-1]
        if not ROOT_CANONICAL_HANDLE_RE.fullmatch(short_name):
            continue
        sources = cmds.listConnections(
            shape,
            source=True,
            destination=False,
            type=MOTION_TRAIL_NODE_TYPE,
        ) or []
        if not sources and cmds.objExists(handle):
            cmds.delete(handle)


def _same_node(left: str, right: str) -> bool:
    left_uuid = cmds.ls(left, uuid=True) or []
    right_uuid = cmds.ls(right, uuid=True) or []
    return bool(left_uuid and right_uuid and left_uuid[0] == right_uuid[0])


def _organize_setup(setup) -> None:
    """Place only the verified owned trail graph in Character infrastructure."""

    from . import export_organization, root_guide

    if isinstance(setup, RootMotionTrail):
        character = root_guide.character_for_guide(setup.guide)
    else:
        character = export_organization._character_for_path(setup.path)
    export_organization.organize_motion_trail(character, setup)


def _unique_setups(values: list[PathMotionTrail]) -> list[PathMotionTrail]:
    result = []
    seen = set()
    for value in values:
        if value.node not in seen:
            seen.add(value.node)
            result.append(value)
    return result


def _long_name(node: str | None) -> str:
    if not node:
        return ""
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else str(node)
