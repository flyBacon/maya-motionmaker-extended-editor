"""Atomic coordinator for temporary table authoring selections."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextvars import ContextVar

import maya.cmds as cmds

from . import clip_manager


class AuthoringBatchError(clip_manager.ClipManagerError):
    pass


_ACTIVE = ContextVar("motionmaker_extended_authoring_batch_active", default=False)


def active_transaction() -> bool:
    """Whether an outer authoring batch currently owns rollback."""

    return bool(_ACTIVE.get())


def run_atomic(
    manager: clip_manager.ClipManager,
    chunk_name: str,
    operations: Iterable[Callable[[], object]],
) -> list[object]:
    """Run preflighted operations as one Maya Undo item or restore all of them."""

    operations = tuple(operations)
    if not operations:
        return []
    if not cmds.undoInfo(query=True, state=True):
        raise AuthoringBatchError("Batch authoring requires Maya Undo to be enabled.")

    active_token = _ACTIVE.set(True)
    chunk_open = False
    wrote = False
    try:
        cmds.undoInfo(openChunk=True, chunkName=chunk_name)
        chunk_open = True
        results = []
        for operation in operations:
            results.append(operation())
            wrote = True
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        return results
    except Exception as error:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
            chunk_open = False
        if wrote or str(cmds.undoInfo(query=True, undoName=True)) == chunk_name:
            if str(cmds.undoInfo(query=True, undoName=True)) != chunk_name:
                raise AuthoringBatchError(
                    "Batch rollback blocked: Maya Undo queue changed."
                ) from error
            try:
                cmds.undo()
                manager.load()
            except Exception as rollback_error:
                raise AuthoringBatchError(
                    "Batch rollback failed; recover the scene before editing."
                ) from rollback_error
        raise
    finally:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
        _ACTIVE.reset(active_token)


def run_records(
    manager: clip_manager.ClipManager,
    chunk_name: str,
    record_ids: Iterable[str],
    operation: Callable[[clip_manager.ClipRecord], object],
    on_progress: Callable[[int, int, clip_manager.ClipRecord], None] | None = None,
) -> list[object]:
    """Resolve each record afresh and run the authoritative single-Clip service.

    The coordinator owns deterministic iteration and the outer transaction only.
    Generator, Path, Guide, canonical and range resolution remain inside the
    supplied single-Clip operation.
    """

    record_ids = tuple(str(record_id) for record_id in record_ids)
    total = len(record_ids)

    def operations():
        for index, record_id in enumerate(record_ids, start=1):
            def run_one(index=index, record_id=record_id):
                record = manager.get(record_id)
                if on_progress is not None:
                    on_progress(index, total, record)
                return operation(record)

            yield run_one

    return run_atomic(manager, chunk_name, operations())
