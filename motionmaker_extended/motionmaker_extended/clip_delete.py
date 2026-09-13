"""Condition-aware orchestration for deleting one managed Clip."""

from __future__ import annotations

from dataclasses import dataclass

import maya.cmds as cmds

from . import authoring_batch, clip_manager as cm
from . import path_authoring, pose_keys, root_guide, root_motion


CHUNK = "MotionMaker Extended Delete Clip"


@dataclass(frozen=True)
class DeleteClipResult:
    record_id: str
    name: str
    source_key_count: int
    path_key_count: int
    guide_removed: bool
    canonical_removed: bool
    had_guide_segment: bool
    had_prepared_range: bool
    warnings: tuple[str, ...] = ()


def delete_clip(manager: cm.ClipManager, record_or_id, failure_hook=None) -> DeleteClipResult:
    """Clear known Clip-owned data and its record as one logical Undo.

    State discovery is deliberately cheap and condition-aware. Guide metadata
    is inspected first; only a persisted segment can enter Guide cleanup. The
    canonical hierarchy is queried only for such an extracted Clip, and only a
    persisted prepared-range entry can enter canonical cleanup.
    """

    manager.load()
    record = (
        manager.get(record_or_id)
        if isinstance(record_or_id, str)
        else record_or_id
    )
    manager.validate_record(record, exclude_record_id=record.record_id)
    resolved = manager.resolve(record)

    guide = root_guide.guide_for_character(resolved.character, migrate=False)
    had_guide_segment = bool(guide and root_guide.has_segment(guide, record))
    prepared_root = (
        root_motion.prepared_root_for_record(manager, record)
        if had_guide_segment
        else ""
    )
    had_prepared_range = bool(prepared_root)

    if not cmds.undoInfo(query=True, state=True):
        raise cm.ClipManagerError("Delete Clip requires Maya Undo to be enabled.")
    metadata_plug = manager.metadata_node + "." + cm.DATA_ATTR
    if (
        cmds.referenceQuery(manager.metadata_node, isNodeReferenced=True)
        or any(cmds.lockNode(manager.metadata_node, query=True, lock=True))
        or cmds.getAttr(metadata_plug, lock=True)
    ):
        raise cm.ClipManagerError("Clip metadata is referenced or locked.")
    metadata_before = cmds.getAttr(metadata_plug)
    wrote = False
    chunk_open = False
    try:
        cmds.undoInfo(openChunk=True, chunkName=CHUNK)
        chunk_open = True
        # Guaranteed owned command identifies the exact transaction on failure.
        cmds.setAttr(metadata_plug, metadata_before, type="string")
        wrote = True

        clear_result = pose_keys.delete_clip_keys(manager, record)
        if failure_hook:
            failure_hook("source")

        path_result = path_authoring.clear_clip_path_keys(manager, record)
        if failure_hook:
            failure_hook("path")

        guide_removed = False
        if had_guide_segment:
            guide_removed = root_guide.delete_for_record(record)
            if not guide_removed:
                raise cm.ClipManagerError(
                    "Expected Root Motion Guide segment was not removed: "
                    + record.name
                )
        if failure_hook:
            failure_hook("guide")

        canonical_removed = False
        if had_prepared_range:
            canonical_removed = root_motion.delete_prepared_for_record(
                manager, record, export_root=prepared_root
            )
            if not canonical_removed:
                raise cm.ClipManagerError(
                    "Expected canonical prepared range was not removed: "
                    + record.name
                )
        if failure_hook:
            failure_hook("canonical")

        manager.delete(record.record_id)
        if failure_hook:
            failure_hook("metadata")

        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        return DeleteClipResult(
            record_id=record.record_id,
            name=record.name,
            source_key_count=clear_result.removed_key_count,
            path_key_count=path_result.removed_key_count,
            guide_removed=guide_removed,
            canonical_removed=canonical_removed,
            had_guide_segment=had_guide_segment,
            had_prepared_range=had_prepared_range,
        )
    except Exception as error:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
            chunk_open = False
        if authoring_batch.active_transaction():
            # The outer batch restores this and all earlier Clip iterations.
            raise
        if wrote:
            if str(cmds.undoInfo(query=True, undoName=True)) != CHUNK:
                raise cm.ClipManagerError(
                    "Delete Clip rollback blocked: Maya Undo queue changed."
                ) from error
            try:
                cmds.undo()
                manager.load()
                restored = manager.get(record.record_id)
                if (
                    cmds.getAttr(metadata_plug) != metadata_before
                    or restored.name != record.name
                ):
                    raise RuntimeError("Restored Clip metadata differs")
            except Exception as rollback_error:
                raise cm.ClipManagerError(
                    "Delete Clip rollback failed; recover the scene before editing."
                ) from rollback_error
        raise
    finally:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
