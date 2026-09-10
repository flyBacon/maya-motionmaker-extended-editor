"""Safe Generator Path assignment for the instance-local Extended Editor."""

from __future__ import annotations

from dataclasses import dataclass

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import motion_trails, path_authoring


GENERATOR_NODE_TYPE = "momaGenerator"


class PathManagementError(RuntimeError):
    """Raised when a Generator/Path authoring operation cannot be completed."""


@dataclass(frozen=True)
class PathAssignment:
    generator: str
    previous_path: str
    path: str
    created: bool


def assign_path_locator(
    generator: str,
    path: str,
    create_motion_trail: bool = False,
) -> PathAssignment:
    """Assign a Path and retarget the always-maintained Extended trail."""

    generator = _require_generator(generator)
    path = motion_trails.require_path(path)
    interface = generator_interface.NodeInterface(generator)
    previous = _path_transform(interface.getPathControl())

    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Assign Path Locator")
    try:
        interface.setPathControl(path)
        assigned = _path_transform(interface.getPathControl())
        if assigned != path:
            raise PathManagementError(
                f"MotionMaker did not assign {path} to {generator}."
            )
        motion_trails.create_path_motion_trail(
            path,
            cmds.playbackOptions(query=True, minTime=True),
            cmds.playbackOptions(query=True, maxTime=True),
        )
        motion_trails.set_extended_motion_trail_visibility(create_motion_trail)
    except Exception:
        interface.setPathControl(previous or None)
        raise
    finally:
        cmds.undoInfo(closeChunk=True)

    return PathAssignment(generator, previous, path, False)


def create_and_assign_path_locator(
    generator: str,
    create_motion_trail: bool = False,
) -> PathAssignment:
    """Create/assign one Path and retarget the always-maintained trail."""

    generator = _require_generator(generator)
    interface = generator_interface.NodeInterface(generator)
    previous = _path_transform(interface.getPathControl())
    path = ""

    cmds.undoInfo(
        openChunk=True,
        chunkName="MotionMaker Extended Create and Assign Path Locator",
    )
    try:
        created = cmds.motionMaker(generator, addPathLocator=True) or []
        if not created:
            raise PathManagementError(
                f"MotionMaker did not create a Path Locator for {generator}."
            )
        path = motion_trails.require_path(created[0])
        path_authoring.configure_created_path(path)
        assigned = _path_transform(interface.getPathControl())
        if assigned != path:
            raise PathManagementError(
                f"MotionMaker created {path}, but did not assign it to {generator}."
            )
        motion_trails.create_path_motion_trail(
            path,
            cmds.playbackOptions(query=True, minTime=True),
            cmds.playbackOptions(query=True, maxTime=True),
        )
        motion_trails.set_extended_motion_trail_visibility(create_motion_trail)
    except Exception:
        interface.setPathControl(previous or None)
        if path and cmds.objExists(path):
            cmds.delete(path)
        raise
    finally:
        cmds.undoInfo(closeChunk=True)

    return PathAssignment(generator, previous, path, True)


def _require_generator(generator: str) -> str:
    matches = cmds.ls(generator, long=True) or []
    if not matches or cmds.nodeType(matches[0]) != GENERATOR_NODE_TYPE:
        raise PathManagementError(f"Not a MotionMaker Generator: {generator}")
    return matches[0]


def _path_transform(path: str | None) -> str:
    if not path or not cmds.objExists(path):
        return ""
    try:
        return motion_trails.require_path(path)
    except motion_trails.MotionTrailError:
        return ""
