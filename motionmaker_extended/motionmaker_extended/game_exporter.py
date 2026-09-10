"""One-way MoMa Clip -> Maya Game Exporter Animation Clip synchronization.

Maya 2027 stores Animation Clips on a ``gameFbxExporter`` dependency node as
the compound multi ``animClips[]``.  This module uses those shipped node
attributes directly, exactly as ``gameFbxExporterAnim.mel`` does.  Ownership is
kept in MotionMaker Extended's own JSON metadata; Autodesk nodes receive no
custom attributes and manually authored exporter clips are never claimed by
name alone.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os

import maya.cmds as cmds
import maya.mel as mel

from . import clip_manager


EXPORTER_NODE_TYPE = "gameFbxExporter"
MODEL_EXPORT_TYPE = 1
ANIMATION_EXPORT_TYPE = 2
DEFAULT_PRESET_NAME = "MoMa Animation Clips"
DEFAULT_PRESET_FILE = "animationClips_defaults.mel"
MODEL_DEFAULT_PRESET_FILE = "model_defaults.mel"


class GameExporterError(clip_manager.ClipManagerError):
    """A predictable exporter preset, ownership, or naming failure."""


@dataclass(frozen=True)
class ExporterClip:
    preset: str
    index: int
    name: str
    start: float
    end: float


def animation_presets() -> list[str]:
    """Return root-namespace Animation Clip presets visible to Autodesk's UI."""

    if not _plugin_loaded():
        return []
    result = []
    for node in cmds.ls(type=EXPORTER_NODE_TYPE, long=True) or []:
        short = node.split("|")[-1]
        if ":" in short:
            continue
        try:
            if int(cmds.getAttr(f"{node}.exportTypeIndex")) == ANIMATION_EXPORT_TYPE:
                result.append(node)
        except Exception:
            continue
    return sorted(result)


def active_animation_preset(create=False) -> str:
    """Resolve Maya's last-selected Animation Clips preset, optionally create one."""

    if create:
        _ensure_plugin()
    presets = animation_presets()
    for attr in ("isTheLastOneSelected", "isTheLastOneUsed"):
        for node in presets:
            try:
                if cmds.getAttr(f"{node}.{attr}"):
                    return node
            except Exception:
                pass
    if presets:
        return presets[0]
    return _create_animation_preset() if create else ""


def inspect_scene_presets() -> dict:
    """Return a deterministic, read-only Game Exporter preset health report."""

    nodes = []
    if _plugin_loaded():
        for node in sorted(cmds.ls(type=EXPORTER_NODE_TYPE, long=True) or []):
            item = {
                "name": node,
                "uuid": clip_manager.node_uuid(node),
                "namespace": node.split("|")[-1].rsplit(":", 1)[0]
                if ":" in node.split("|")[-1] else "",
            }
            for attr in (
                "exportTypeIndex", "isTheLastOneSelected", "isTheLastOneUsed",
                "exportPath", "selectionSetName",
            ):
                try:
                    item[attr] = cmds.getAttr(f"{node}.{attr}")
                except Exception:
                    item[attr] = None
            try:
                item["animClips"] = [
                    {
                        "index": clip.index,
                        "name": clip.name,
                        "start": clip.start,
                        "end": clip.end,
                    }
                    for clip in exporter_clips(node)
                ] if item["exportTypeIndex"] == ANIMATION_EXPORT_TYPE else []
            except Exception as exc:
                item["animClips"] = {"error": str(exc)}
            nodes.append(item)

    model = [item for item in nodes if item.get("exportTypeIndex") == MODEL_EXPORT_TYPE]
    animation = [
        item for item in nodes if item.get("exportTypeIndex") == ANIMATION_EXPORT_TYPE
    ]
    issues = []
    if nodes and not model:
        issues.append(
            "No Model preset exists. Maya's gameExp_CreateDefaultPresets only creates "
            "defaults when there are zero exporter nodes, so an animation-only scene "
            "can leave the Model tab with an empty current preset."
        )
    if nodes and not animation:
        issues.append("No Animation Clips preset exists.")
    used = [item["name"] for item in nodes if item.get("isTheLastOneUsed")]
    if len(used) > 1:
        issues.append("Multiple presets are marked isTheLastOneUsed: " + ", ".join(used))
    current = ""
    try:
        current = _current_game_exporter_node()
    except Exception:
        pass
    if current and not cmds.objExists(current):
        issues.append(f"MEL current preset points to a missing node: {current}")
    return {"current_mel_node": current, "nodes": nodes, "issues": issues}


def open_game_exporter() -> str:
    """Open/raise Autodesk's shipped Game Exporter and set current time to -1.

    This is intentionally presentation-only: it does not sync Clips, select a
    preset/object set, Prepare, Generate, or export.  ``gameFbxExporter()`` is
    the public MEL entry used by Maya's own menu.
    """

    _ensure_plugin()
    cmds.currentTime(-1, edit=True)
    mel.eval('source "gameFbxExporter.mel"; gameFbxExporter();')
    if cmds.window("gameExporterWindow", exists=True):
        try:
            cmds.showWindow("gameExporterWindow")
        except Exception:
            pass
    return "gameExporterWindow"


def exporter_clips(preset: str) -> list[ExporterClip]:
    preset = _require_animation_preset(preset)
    indices = cmds.getAttr(f"{preset}.animClips", multiIndices=True) or []
    indices = [int(index) for index in indices]
    if indices != list(range(len(indices))):
        raise GameExporterError(
            f"Game Exporter preset has sparse animClips indices: {preset} {indices}"
        )
    result = []
    for index in indices:
        base = f"{preset}.animClips[{index}]"
        result.append(
            ExporterClip(
                preset=preset,
                index=index,
                name=cmds.getAttr(f"{base}.animClipName") or "",
                start=float(cmds.getAttr(f"{base}.animClipStart")),
                end=float(cmds.getAttr(f"{base}.animClipEnd")),
            )
        )
    return result


def sync_status(manager: clip_manager.ClipManager, record) -> str:
    """Return Synced / Out of Sync / Not Synced / Exporter Missing."""

    mapping = manager.exporter_mappings.get(record.record_id)
    if not manager.is_export_selected(record):
        return "Remove on Sync" if mapping else "Excluded"
    if not mapping:
        return "Not Synced"
    preset = clip_manager.resolve_uuid(str(mapping.get("preset_uuid", "")), EXPORTER_NODE_TYPE)
    if not preset:
        return "Exporter Missing"
    try:
        entry = _resolve_owned_entry(preset, mapping)
    except GameExporterError:
        return "Exporter Invalid"
    if entry is None:
        return "Out of Sync"
    desired = _desired_values(record)
    return "Synced" if _entry_values(entry) == desired else "Out of Sync"


def sync_clip(
    manager: clip_manager.ClipManager,
    record_or_id,
    _cleanup_deleted=True,
) -> ExporterClip:
    """Create or update one safely-owned Game Exporter Animation Clip."""

    _assert_sync_preset_integrity()
    if _cleanup_deleted:
        _removed, cleanup_failures = cleanup_deleted_clips(manager)
        if cleanup_failures:
            details = "; ".join(f"{name}: {exc}" for name, exc in cleanup_failures)
            raise GameExporterError(
                "Could not safely clean deleted MoMa Clip(s): " + details
            )
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    manager.validate_record(record, exclude_record_id=record.record_id)
    mapping = manager.exporter_mappings.get(record.record_id)

    if mapping:
        preset = clip_manager.resolve_uuid(
            str(mapping.get("preset_uuid", "")), EXPORTER_NODE_TYPE
        )
        if not preset:
            raise GameExporterError(
                f'Clip "{record.name}" mapped Game Exporter preset is missing.'
            )
        entry = _resolve_owned_entry(preset, mapping)
        if entry is None:
            raise GameExporterError(
                f'Clip "{record.name}" exporter ownership can no longer be identified safely; '
                "no exporter entry was modified."
            )
        index = entry.index
        conflicts = [
            item
            for item in exporter_clips(preset)
            if item.index != index and item.name == record.name
        ]
        if conflicts:
            raise GameExporterError(
                f'Another Game Exporter Clip already uses name "{record.name}"; '
                "no exporter entry was modified."
            )
    else:
        preset = active_animation_preset(create=True)
        clips = exporter_clips(preset)
        conflicts = [item for item in clips if item.name == record.name]
        if conflicts:
            raise GameExporterError(
                f'Game Exporter already contains unmanaged Clip "{record.name}"; '
                "rename either Clip before syncing."
            )
        index = len(clips)

    _write_entry(
        preset,
        index,
        *_desired_values(record),
        initialize_export=not bool(mapping),
    )
    entry = _entry_at(preset, index)
    manager.exporter_mappings[record.record_id] = _mapping_for(entry)
    manager.save()
    refresh_game_exporter_ui(preset)
    return entry


def sync_all(manager: clip_manager.ClipManager):
    """Sync every valid Manager Clip, returning ``(synced, failures)``."""

    _assert_sync_preset_integrity()
    synced = []
    _removed, cleanup_failures = cleanup_deleted_clips(manager)
    failures = [(None, exc) for _name, exc in cleanup_failures]
    for record in list(manager.records):
        try:
            synced.append(sync_clip(manager, record, _cleanup_deleted=False))
        except Exception as exc:
            failures.append((record, exc))
    return synced, failures


def sync_selected(manager: clip_manager.ClipManager):
    """Sync checked Clips and remove unchecked rows previously owned by Extended."""

    _assert_sync_preset_integrity()
    records = list(manager.export_selected_records())
    keep_ids = {record.record_id for record in records}
    synced = []
    _removed, cleanup_failures = cleanup_unselected_clips(manager, keep_ids)
    failures = [(None, exc) for _name, exc in cleanup_failures]
    for record in records:
        try:
            synced.append(sync_clip(manager, record, _cleanup_deleted=False))
        except Exception as exc:
            failures.append((record, exc))
    return synced, failures


def cleanup_deleted_clips(manager: clip_manager.ClipManager):
    """Remove exporter rows owned by records deleted from the Clip Manager.

    Deleting a MoMa Clip only leaves a top-level ownership tombstone. The next
    explicit Sync performs this cleanup. Entries are removed only when the old
    exact fingerprint is unique; ambiguous rows are retained and reported.
    """

    return _cleanup_owned_clips(
        manager,
        {record.record_id for record in manager.records},
    )


def cleanup_unselected_clips(manager: clip_manager.ClipManager, selected_ids=None):
    """Remove owned rows for deleted or currently unchecked Manager Clips."""

    keep_ids = (
        {record.record_id for record in manager.export_selected_records()}
        if selected_ids is None
        else {str(record_id) for record_id in selected_ids}
    )
    return _cleanup_owned_clips(manager, keep_ids)


def _cleanup_owned_clips(manager: clip_manager.ClipManager, keep_ids):
    unwanted_ids = [
        record_id
        for record_id in manager.exporter_mappings
        if record_id not in keep_ids
    ]
    removed = []
    failures = []
    touched_presets = {}

    for record_id in unwanted_ids:
        mapping = manager.exporter_mappings[record_id]
        label = str(mapping.get("last_name", record_id))
        preset = clip_manager.resolve_uuid(
            str(mapping.get("preset_uuid", "")), EXPORTER_NODE_TYPE
        )
        if not preset:
            # The entire preset is already gone; the tombstone has nothing left
            # to own and can be discarded without touching scene data.
            del manager.exporter_mappings[record_id]
            removed.append(label)
            continue
        try:
            fingerprint = _mapping_fingerprint(mapping)
            matches = [
                item
                for item in exporter_clips(preset)
                if fingerprint is not None and _entry_values(item) == fingerprint
            ]
            if len(matches) != 1:
                raise GameExporterError(
                    "owned exporter row is missing or ambiguous; nothing was deleted"
                )
            _remove_entry(preset, matches[0].index)
            del manager.exporter_mappings[record_id]
            removed.append(label)
            touched_presets[clip_manager.node_uuid(preset)] = preset
        except Exception as exc:
            failures.append((label, exc))

    if removed:
        # Autodesk keeps animClips dense by copying rows left before removing the
        # final multi element. Repair surviving mapping indices from fingerprints.
        for mapping in manager.exporter_mappings.values():
            preset = clip_manager.resolve_uuid(
                str(mapping.get("preset_uuid", "")), EXPORTER_NODE_TYPE
            )
            if not preset or clip_manager.node_uuid(preset) not in touched_presets:
                continue
            entry = _resolve_owned_entry(preset, mapping)
            if entry is not None:
                mapping.update(_mapping_for(entry))
        manager.save()
        for preset in touched_presets.values():
            refresh_game_exporter_ui(preset)
    return removed, failures


def refresh_game_exporter_ui(preset: str) -> bool:
    """Refresh an open matching Animation Clips tab; never opens or clicks the UI."""

    if not cmds.window("gameExporterWindow", exists=True):
        return False
    if not cmds.tabLayout("gameExporterTabLayout", exists=True):
        return False
    try:
        if int(cmds.tabLayout("gameExporterTabLayout", query=True, selectTabIndex=True)) != 2:
            return False
        # A bare global declaration followed by a bare variable expression is a
        # syntax error in Maya 2027. MEL returns the value of the final assignment.
        current = _current_game_exporter_node()
        if not current or clip_manager.node_uuid(current) != clip_manager.node_uuid(preset):
            return False
        mel.eval("gameExp_CreateScrollAnimationClipLayout()")
        return True
    except Exception:
        # Stored scene data remains authoritative. Autodesk will rebuild from it
        # on tab switch or the next Game Exporter open.
        return False


def _current_game_exporter_node() -> str:
    """Read Autodesk's current preset MEL global without a bare-expression error."""

    return mel.eval(
        'global string $gGameFbxExporterCurrentNode; '
        'string $mmeCurrentExporterNode; '
        '$mmeCurrentExporterNode = $gGameFbxExporterCurrentNode;'
    ) or ""


def _plugin_loaded() -> bool:
    try:
        return bool(cmds.pluginInfo("gameFbxExporter", query=True, loaded=True))
    except Exception:
        return False


def _ensure_plugin():
    if not _plugin_loaded():
        try:
            cmds.loadPlugin("gameFbxExporter", quiet=True)
        except Exception as exc:
            raise GameExporterError(f"Could not load Maya Game Exporter plug-in: {exc}")


def _create_animation_preset() -> str:
    """Create one preset using Autodesk's shipped default attribute preset."""

    _ensure_plugin()
    existing = cmds.ls(type=EXPORTER_NODE_TYPE, long=True) or []
    model_presets = [
        node for node in existing
        if _safe_export_type(node) == MODEL_EXPORT_TYPE
    ]
    if existing and not model_presets:
        report = inspect_scene_presets()
        raise GameExporterError(
            "Game Exporter scene state has Animation/other presets but no Model preset. "
            "Sync refused without auto-repairing user preset infrastructure. Diagnostic: "
            + "; ".join(report["issues"])
        )
    # Maya's shipped startup creates no defaults once *any* exporter node
    # exists. If this is a pristine scene, create the shipped Model companion
    # first so Extended never manufactures the animation-only corruption state.
    if not existing:
        _create_preset_from_default("Game Exporter Model", MODEL_DEFAULT_PRESET_FILE)
    return _create_preset_from_default(DEFAULT_PRESET_NAME, DEFAULT_PRESET_FILE)


def _create_preset_from_default(preset_name: str, preset_file: str) -> str:
    node = cmds.createNode(
        EXPORTER_NODE_TYPE,
        name="motionMakerExtendedGameExporterPreset#",
        skipSelect=True,
    )
    try:
        mel.eval('source "gameFbxExporter.mel"')
        maya_location = os.environ.get("MAYA_LOCATION", "")
        preset_path = os.path.join(
            maya_location,
            "scripts",
            "gameFbxExporterPresets",
            preset_file,
        )
        if not os.path.isfile(preset_path):
            raise GameExporterError(f"Shipped Game Exporter preset not found: {preset_path}")
        mel.eval(
            "gameExp_ApplyPresetOnNode({0}, {1})".format(
                json.dumps(node), json.dumps(preset_path)
            )
        )
        cmds.setAttr(f"{node}.presetName", preset_name, type="string")
        return (cmds.ls(node, long=True) or [node])[0]
    except Exception:
        if cmds.objExists(node):
            cmds.delete(node)
        raise


def _safe_export_type(node):
    try:
        return int(cmds.getAttr(f"{node}.exportTypeIndex"))
    except Exception:
        return -1


def _assert_sync_preset_integrity():
    """Refuse writes to the proven animation-only broken preset state."""

    if not _plugin_loaded():
        return
    nodes = cmds.ls(type=EXPORTER_NODE_TYPE, long=True) or []
    if nodes and not any(_safe_export_type(node) == MODEL_EXPORT_TYPE for node in nodes):
        report = inspect_scene_presets()
        raise GameExporterError(
            "Game Exporter has no Model preset; Sync made no changes. Use "
            "inspect_scene_presets() for diagnostics and repair the preset state "
            "explicitly. " + "; ".join(report["issues"])
        )


def _require_animation_preset(preset: str) -> str:
    preset = clip_manager.require_node(preset, EXPORTER_NODE_TYPE, "Game Exporter preset")
    if int(cmds.getAttr(f"{preset}.exportTypeIndex")) != ANIMATION_EXPORT_TYPE:
        raise GameExporterError(f"Not an Animation Clips Game Exporter preset: {preset}")
    return preset


def _desired_values(record) -> tuple[str, float, float]:
    return record.name, float(record.start_frame), float(record.end_frame)


def _entry_values(entry: ExporterClip) -> tuple[str, float, float]:
    return entry.name, float(entry.start), float(entry.end)


def _mapping_for(entry: ExporterClip) -> dict:
    return {
        "preset_uuid": clip_manager.node_uuid(entry.preset),
        "index": int(entry.index),
        "last_name": entry.name,
        "last_start": float(entry.start),
        "last_end": float(entry.end),
    }


def _mapping_fingerprint(mapping) -> tuple[str, float, float] | None:
    try:
        return (
            str(mapping["last_name"]),
            float(mapping["last_start"]),
            float(mapping["last_end"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _resolve_owned_entry(preset: str, mapping) -> ExporterClip | None:
    """Resolve by prior exact fingerprint, surviving Autodesk index compaction."""

    clips = exporter_clips(preset)
    fingerprint = _mapping_fingerprint(mapping)
    if fingerprint is None:
        return None
    try:
        mapped_index = int(mapping.get("index", -1))
    except (TypeError, ValueError):
        mapped_index = -1
    matches = [item for item in clips if _entry_values(item) == fingerprint]
    if 0 <= mapped_index < len(clips):
        candidate = clips[mapped_index]
        if _entry_values(candidate) == fingerprint and len(matches) == 1:
            return candidate
    return matches[0] if len(matches) == 1 else None


def _entry_at(preset: str, index: int) -> ExporterClip:
    base = f"{preset}.animClips[{int(index)}]"
    return ExporterClip(
        preset=preset,
        index=int(index),
        name=cmds.getAttr(f"{base}.animClipName") or "",
        start=float(cmds.getAttr(f"{base}.animClipStart")),
        end=float(cmds.getAttr(f"{base}.animClipEnd")),
    )


def _write_entry(
    preset: str,
    index: int,
    name: str,
    start: float,
    end: float,
    initialize_export=False,
):
    preset = _require_animation_preset(preset)
    base = f"{preset}.animClips[{int(index)}]"
    cmds.setAttr(f"{base}.animClipName", str(name), type="string")
    cmds.setAttr(f"{base}.animClipStart", float(start))
    cmds.setAttr(f"{base}.animClipEnd", float(end))
    # This is the native default used by gameExp_AddNewAnimationClip. Existing
    # owned entries keep the user's Export Clip checkbox untouched.
    if initialize_export:
        cmds.setAttr(f"{base}.exportAnimClip", True)


def _remove_entry(preset: str, index: int):
    """Remove one row using Maya 2027 Game Exporter's dense-index semantics."""

    preset = _require_animation_preset(preset)
    rows = []
    for entry in exporter_clips(preset):
        base = f"{preset}.animClips[{entry.index}]"
        rows.append(
            {
                "name": entry.name,
                "start": entry.start,
                "end": entry.end,
                "export": bool(cmds.getAttr(f"{base}.exportAnimClip")),
                "source": cmds.getAttr(f"{base}.animClipSrcNode") or "",
                "clip_id": int(cmds.getAttr(f"{base}.animClipId")),
            }
        )
    index = int(index)
    if index < 0 or index >= len(rows):
        raise GameExporterError(f"Game Exporter Clip index is invalid: {index}")
    rows.pop(index)

    for destination, row in enumerate(rows):
        base = f"{preset}.animClips[{destination}]"
        cmds.setAttr(f"{base}.animClipName", row["name"], type="string")
        cmds.setAttr(f"{base}.animClipStart", row["start"])
        cmds.setAttr(f"{base}.animClipEnd", row["end"])
        cmds.setAttr(f"{base}.exportAnimClip", row["export"])
        cmds.setAttr(f"{base}.animClipSrcNode", row["source"], type="string")
        cmds.setAttr(f"{base}.animClipId", row["clip_id"])

    # The old final element is now either duplicated or is the removed row.
    cmds.removeMultiInstance(
        f"{preset}.animClips[{len(rows)}]",
        b=True,
    )
