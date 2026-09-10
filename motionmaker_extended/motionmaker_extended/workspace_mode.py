"""Instance-local Animation/Root Motion presentation state for Extended.

This service never changes Clip records, export-set membership, animation, or
MotionMaker ownership.  Root Motion Mode is deliberately transient: Character
representation values are restored before scene save/close and on shutdown.
"""

from __future__ import annotations

from dataclasses import dataclass

import maya.OpenMaya as om
import maya.cmds as cmds

from . import (
    character_export,
    clip_manager,
    generator_management,
    reference_mesh,
    root_guide,
    root_motion,
    viewport_display,
)


ANIMATION = "animation"
ROOT_MOTION = "root_motion"
# Compatibility aliases for older scripts/tests; UI terminology is 0.15-only.
AUTHORING = ANIMATION
EXPORT = ROOT_MOTION


class WorkspaceModeError(RuntimeError):
    pass


@dataclass(frozen=True)
class CharacterDisplaySnapshot:
    identity: str
    resolution: int | float
    skeleton: int | float


class WorkspaceModeController:
    """Scene-wide display mode owned by one Extended editor instance."""

    def __init__(self):
        self._mode = ANIMATION
        self._snapshots: dict[str, CharacterDisplaySnapshot] = {}
        self._callbacks = []
        self._shutdown = False
        self._save_suspended = False
        self._viewport = viewport_display.ViewportDisplayController()
        self._install_callbacks()
        self._apply_owned_visibility(False)
        self._viewport.apply_authoring()

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_export(self) -> bool:
        return self._mode == ROOT_MOTION

    @property
    def is_root_motion(self) -> bool:
        return self._mode == ROOT_MOTION

    def set_mode(self, mode: str):
        mode = str(mode).lower()
        if mode not in (ANIMATION, ROOT_MOTION):
            raise WorkspaceModeError(f"Unknown workspace mode: {mode}")
        if mode == self._mode:
            self.refresh()
            return
        if mode == ROOT_MOTION:
            self._enter_export()
        else:
            self._enter_authoring()

    def refresh(self):
        """Apply the active mode to newly created/deleted owned infrastructure."""

        if self._shutdown or self._save_suspended:
            return
        if self.is_export:
            for character in _characters():
                self._snapshot_character(character)
                _set_character_export_display(character)
            self._drop_missing_snapshots()
            self._apply_owned_visibility(True)
            self._viewport.apply_export()
        else:
            self._apply_owned_visibility(False)
            self._viewport.apply_authoring()

    def reset_for_scene_change(self):
        """A new/opened scene always begins in non-destructive Animation Mode."""

        self._snapshots.clear()
        self._save_suspended = False
        self._mode = ANIMATION
        self._apply_owned_visibility(False)
        self._viewport.apply_authoring()

    def shutdown(self):
        if self._shutdown:
            return
        try:
            if self.is_export or self._save_suspended:
                self._restore_character_controls()
            self._apply_owned_visibility(False)
        finally:
            self._mode = ANIMATION
            self._save_suspended = False
            self._snapshots.clear()
            self._viewport.shutdown()
            for callback in self._callbacks:
                try:
                    om.MMessage.removeCallback(callback)
                except Exception:
                    pass
            self._callbacks = []
            self._shutdown = True

    def _enter_export(self):
        characters = _characters()
        captured_now = []
        try:
            for character in characters:
                identity = self._snapshot_character(character)
                captured_now.append(identity)
                _set_character_export_display(character)
            self._mode = ROOT_MOTION
            self._apply_owned_visibility(True)
            self._viewport.apply_export()
        except Exception:
            self._restore_character_controls(captured_now)
            self._apply_owned_visibility(False)
            raise

    def _enter_authoring(self):
        self._restore_character_controls()
        self._apply_owned_visibility(False)
        self._viewport.apply_authoring()
        self._snapshots.clear()
        self._mode = ANIMATION

    def _snapshot_character(self, character: str) -> str:
        identity = character_export.character_identity(character)
        if identity not in self._snapshots:
            self._snapshots[identity] = CharacterDisplaySnapshot(
                identity=identity,
                resolution=cmds.getAttr(character + ".CharacterResolution"),
                skeleton=cmds.getAttr(character + ".CharacterSkeleton"),
            )
        return identity

    def _restore_character_controls(self, identities=None):
        wanted = set(identities) if identities is not None else set(self._snapshots)
        live = _characters_by_identity()
        for identity in wanted:
            snapshot = self._snapshots.get(identity)
            character = live.get(identity, "")
            if not snapshot or not character:
                continue
            _safe_set(character + ".CharacterResolution", snapshot.resolution)
            _safe_set(character + ".CharacterSkeleton", snapshot.skeleton)

    def _drop_missing_snapshots(self):
        live = set(_characters_by_identity())
        self._snapshots = {
            identity: snapshot
            for identity, snapshot in self._snapshots.items()
            if identity in live
        }

    def _apply_owned_visibility(self, visible: bool):
        if not visible:
            root_guide.set_all_visibility(False)
        for character in _characters():
            for generator in _generators_for_character(character):
                try:
                    visualization = generator_management.generator_visualization(generator)
                except Exception:
                    visualization = ""
                _set_hierarchy_visible(visualization, visible, include_shapes=True)
            try:
                roots = root_motion.find_character_export_roots(character)
            except Exception:
                roots = []
            for root in roots:
                if visible:
                    try:
                        root_motion.ensure_export_joint_visibility(root)
                    except Exception as exc:
                        cmds.warning(
                            f"MotionMaker Extended could not normalize export joint visibility: {exc}"
                        )
                _set_hierarchy_visible(root, visible)
            try:
                group = reference_mesh.find_reference_group(character)
            except Exception:
                group = ""
            _set_hierarchy_visible(group, visible)

    def _install_callbacks(self):
        callbacks = (
            (om.MSceneMessage.kBeforeSave, _before_save),
            (om.MSceneMessage.kAfterSave, _after_save),
            (om.MSceneMessage.kBeforeOpen, _before_scene_change),
            (om.MSceneMessage.kBeforeNew, _before_scene_change),
        )
        for message, callback in callbacks:
            try:
                self._callbacks.append(om.MSceneMessage.addCallback(message, callback, self))
            except Exception:
                pass

    def _suspend_for_save(self):
        if not self.is_export or self._save_suspended:
            return
        self._restore_character_controls()
        self._apply_owned_visibility(False)
        self._save_suspended = True

    def _resume_after_save(self):
        if not self.is_export or not self._save_suspended:
            return
        self._save_suspended = False
        for character in _characters():
            self._snapshot_character(character)
            _set_character_export_display(character)
        self._apply_owned_visibility(True)


def _characters() -> list[str]:
    return sorted(cmds.ls(type=clip_manager.CHARACTER_NODE_TYPE, long=True) or [])


def _characters_by_identity() -> dict[str, str]:
    result = {}
    for character in _characters():
        try:
            result[character_export.character_identity(character)] = character
        except Exception:
            pass
    return result


def _generators_for_character(character: str) -> list[str]:
    children = cmds.listRelatives(character, children=True, fullPath=True) or []
    return [node for node in children if cmds.nodeType(node) == clip_manager.GENERATOR_NODE_TYPE]


def _enum_index(node: str, attribute: str, wanted: str) -> int:
    values = cmds.attributeQuery(attribute, node=node, listEnum=True) or []
    labels = values[0].split(":") if values else []
    normalized = [label.strip().lower().replace(" ", "") for label in labels]
    target = wanted.strip().lower().replace(" ", "")
    if target not in normalized:
        raise WorkspaceModeError(
            f"{node}.{attribute} has no {wanted!r} enum value: {labels}"
        )
    return normalized.index(target)


def _set_character_export_display(character: str):
    resolution = _enum_index(character, "CharacterResolution", "none")
    skeleton = _enum_index(character, "CharacterSkeleton", "off")
    for attr, value in (("CharacterResolution", resolution), ("CharacterSkeleton", skeleton)):
        if cmds.getAttr(character + "." + attr) != value:
            cmds.setAttr(character + "." + attr, value)


def _safe_set(plug: str, value):
    if not cmds.objExists(plug):
        return
    try:
        if cmds.getAttr(plug) != value:
            cmds.setAttr(plug, value)
    except Exception as exc:
        cmds.warning(f"MotionMaker Extended could not restore {plug}: {exc}")


def _set_hierarchy_visible(node: str, visible: bool, include_shapes: bool = False):
    if not node or not cmds.objExists(node):
        return
    _safe_set(node + ".visibility", bool(visible))
    if include_shapes:
        for shape in cmds.listRelatives(node, shapes=True, fullPath=True) or []:
            _safe_set(shape + ".visibility", bool(visible))


def _before_save(*args):
    controller = args[-1] if args else None
    if controller and not controller._shutdown:
        controller._suspend_for_save()


def _after_save(*args):
    controller = args[-1] if args else None
    if controller and not controller._shutdown:
        controller._resume_after_save()


def _before_scene_change(*args):
    controller = args[-1] if args else None
    if controller and not controller._shutdown:
        if controller.is_export or controller._save_suspended:
            controller._restore_character_controls()
        controller._apply_owned_visibility(False)
