"""Small, scene-safe Path Locator authoring policies for the Extended Editor."""

from __future__ import annotations

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import motion_trails


NON_KEYABLE_CHANNELS = (
    "rotateX",
    "rotateY",
    "rotateZ",
    "scaleX",
    "scaleY",
    "scaleZ",
    "visibility",
)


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
