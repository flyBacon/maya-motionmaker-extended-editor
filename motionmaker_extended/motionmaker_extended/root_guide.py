"""Persistent, Maya-native holistic Root Motion Guides.

There is exactly one top-level Guide locator per MotionMaker Character. Each
Clip owns only a non-overlapping segment of its four animation curves and one
metadata entry. Extraction replaces that segment; Graph Editor edits remain
ordinary Maya keys; Bake samples only the selected Clip segment.

Schema 1 (0.15.0) stored one locator per Clip. Schema 2 migrates those marked
locators into the Character Guide without trusting names and deletes the old
assets only after all keyed segments have been copied and verified.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re

import maya.cmds as cmds

from . import character_export, clip_manager


GUIDE_MARKER_ATTR = "motionMakerExtendedRootMotionGuide"
GUIDE_SCHEMA_ATTR = "motionMakerExtendedRootMotionGuideSchema"
GUIDE_RECORD_ATTR = "motionMakerExtendedClipRecordId"  # schema-1 migration only
GUIDE_CHARACTER_ID_ATTR = "motionMakerExtendedSourceCharacterIdentity"
GUIDE_METADATA_ATTR = "motionMakerExtendedRootMotionGuideJson"
GUIDE_CHARACTER_MESSAGE_ATTR = "motionMakerExtendedSourceCharacter"
GUIDE_GENERATOR_MESSAGE_ATTR = "motionMakerExtendedSourceGenerator"  # legacy
GUIDE_ACTION_MESSAGE_ATTR = "motionMakerExtendedSourceActionStyle"  # legacy
GUIDE_VISUALIZATION_MESSAGE_ATTR = "motionMakerExtendedSourceVisualization"  # legacy
GUIDE_SCHEMA_VERSION = 2
LEGACY_GUIDE_SCHEMA_VERSION = 1
GUIDE_CHANNELS = ("translateX", "translateY", "translateZ", "rotateY")
GUIDE_STATE_MISSING = "missing"
GUIDE_STATE_CURRENT = "current"
GUIDE_STATE_STALE = "stale"
GUIDE_STATE_INVALID = "invalid"
TIME_TOLERANCE = 1.0e-6
CURVE_SIGNATURE_SCHEMA = 2
# Maya can round-trip a double through native curve edits with a one-ULP tail
# difference (the production repro was 1.7e-21 in a Guide key and 1.8e-13
# degrees in a derived tangent angle).  Ten decimal places remain far tighter
# than any Root Motion validation tolerance while making the fingerprint about
# authored/evaluated animation rather than binary float representation.
SIGNATURE_DECIMAL_PLACES = 10


class RootGuideError(clip_manager.ClipManagerError):
    """A predictable Guide ownership, persistence, or curve failure."""


class RootGuideOverwriteError(RootGuideError):
    """Raised when re-extraction would overwrite artist-edited Guide keys."""


@dataclass(frozen=True)
class GuideSample:
    time: float
    translate: tuple[float, float, float]
    yaw_degrees: float


@dataclass(frozen=True)
class RootGuideAsset:
    node: str
    record_id: str
    character_identity: str
    metadata: dict


@dataclass(frozen=True)
class RootGuideState:
    state: str
    label: str
    detail: str
    guide: str = ""
    modified: bool = False


@dataclass(frozen=True)
class SimplifyResult:
    guide: str
    record_id: str
    start: float
    end: float
    curves: tuple[str, ...]


def find_guides(record_id: str | None = None) -> list[str]:
    """Return strictly marked Guides, optionally containing one Clip segment."""

    result = []
    for node in cmds.ls(type="transform", long=True) or []:
        if not _is_guide(node):
            continue
        if record_id is None:
            result.append(node)
            continue
        if _schema(node) >= GUIDE_SCHEMA_VERSION:
            try:
                if str(record_id) in _all_metadata(node).get("segments", {}):
                    result.append(node)
            except Exception:
                continue
        else:
            try:
                if str(cmds.getAttr(f"{node}.{GUIDE_RECORD_ATTR}") or "") == str(record_id):
                    result.append(node)
            except Exception:
                continue
    return sorted(result)


def guide_for_character(character_or_identity: str, required=False, migrate=True) -> str:
    """Resolve the one Character Guide, migrating marked 0.15.0 assets lazily."""

    character = ""
    if character_or_identity and cmds.objExists(character_or_identity):
        character = clip_manager.require_node(
            character_or_identity, clip_manager.CHARACTER_NODE_TYPE, "Character"
        )
        identity = character_export.character_identity(character)
    else:
        identity = str(character_or_identity)
    holistic, legacy = _guides_for_identity(identity)
    if len(holistic) > 1:
        raise RootGuideError(
            "Multiple holistic Root Motion Guides own one Character: "
            + ", ".join(holistic)
        )
    if legacy and migrate:
        if not character:
            character = _character_from_guide(legacy[0])
        if character:
            return _migrate_legacy_guides(character, holistic[0] if holistic else "", legacy)
    result = holistic[0] if holistic else ""
    if required and not result:
        raise RootGuideError(
            "Root Motion Guide is missing. Extract Root Motion before Bake."
        )
    return result


def guide_for_record(record_or_id, required=False) -> str:
    """Resolve the Character Guide associated with a Clip."""

    if hasattr(record_or_id, "record_id"):
        record = record_or_id
        generator = clip_manager.resolve_uuid(
            record.generator_uuid, clip_manager.GENERATOR_NODE_TYPE
        )
        if not generator:
            if required:
                raise RootGuideError("Clip Generator is missing.")
            return ""
        character = clip_manager.character_for_generator(generator)
        return guide_for_character(character, required=required, migrate=True)

    record_id = str(record_or_id)
    matches = find_guides(record_id)
    if len(matches) > 1:
        raise RootGuideError(
            f"Multiple Extended Root Motion Guides contain Clip {record_id}: "
            + ", ".join(matches)
        )
    if required and not matches:
        raise RootGuideError(
            "Root Motion Guide is missing. Extract Root Motion before Bake."
        )
    return matches[0] if matches else ""


def has_segment(guide: str, record_or_id) -> bool:
    record_id = _record_id(record_or_id)
    return record_id in _all_metadata(require_guide(guide)).get("segments", {})


def create_or_update(
    record,
    resolved,
    visualization: str,
    samples: list[GuideSample] | tuple[GuideSample, ...],
    metadata: dict,
    overwrite_modified=False,
) -> RootGuideAsset:
    """Transactionally replace only one Clip range on its Character Guide."""

    samples = tuple(samples)
    if not samples:
        raise RootGuideError("Root Motion extraction produced no Guide samples.")
    _validate_samples(samples)
    character_identity = character_export.character_identity(resolved.character)
    existing = guide_for_character(resolved.character, migrate=True)
    old_segment = metadata_for_record(existing, record, required=False) if existing else {}
    if existing and old_segment and is_artist_modified(existing, record) and not overwrite_modified:
        raise RootGuideOverwriteError(
            "This Clip range contains manual Root Motion Guide edits. Re-extraction "
            "would replace them; explicitly confirm Re-extract first."
        )

    temporary = cmds.spaceLocator(name="MME_RootMotionGuide_TMP")[0]
    temporary = _long(temporary)
    try:
        _initialize_guide(temporary, character_identity, resolved.character)
        _key_samples(temporary, samples)
        _validate_keyed_samples(temporary, samples)
        segment = dict(metadata)
        segment.update(
            {
                "guide_schema": GUIDE_SCHEMA_VERSION,
                "record_id": record.record_id,
                "character_identity": character_identity,
                "generator_uuid": clip_manager.node_uuid(resolved.generator),
                "action_style_uuid": clip_manager.node_uuid(resolved.action_style),
                "visualization_uuid": clip_manager.node_uuid(visualization),
                "start": float(record.start_frame),
                "end": float(record.end_frame),
                "stale": False,
                "stale_reason": "",
            }
        )
        segment["extracted_signature"] = curve_signature(
            temporary, record.start_frame, record.end_frame
        )
        segment["signature_schema"] = CURVE_SIGNATURE_SCHEMA

        if existing:
            cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Extract Root Motion")
            chunk_open = True
            try:
                clear_ranges = [(float(record.start_frame), float(record.end_frame))]
                if old_segment:
                    clear_ranges.append(
                        (float(old_segment.get("start")), float(old_segment.get("end")))
                    )
                for start, end in _merge_ranges(clear_ranges):
                    cmds.cutKey(
                        existing,
                        attribute=list(GUIDE_CHANNELS),
                        time=(start, end),
                        clear=True,
                    )
                _key_samples(existing, samples)
                _validate_keyed_samples(existing, samples)
                segment["extracted_signature"] = curve_signature(
                    existing, record.start_frame, record.end_frame
                )
                segment["signature_schema"] = CURVE_SIGNATURE_SCHEMA
                payload = _all_metadata(existing)
                payload["guide_schema"] = GUIDE_SCHEMA_VERSION
                payload["character_identity"] = character_identity
                payload.setdefault("segments", {})[record.record_id] = segment
                _connect_owner(existing, GUIDE_CHARACTER_MESSAGE_ATTR, resolved.character)
                _set_metadata(existing, payload)
                cmds.undoInfo(closeChunk=True)
                chunk_open = False
            except Exception:
                if chunk_open:
                    cmds.undoInfo(closeChunk=True)
                    try:
                        cmds.undo()
                    except Exception:
                        pass
                raise
            finally:
                if cmds.objExists(temporary):
                    cmds.delete(temporary)
            node = _long(existing)
        else:
            payload = {
                "guide_schema": GUIDE_SCHEMA_VERSION,
                "character_identity": character_identity,
                "segments": {record.record_id: segment},
            }
            _set_metadata(temporary, payload)
            node = _long(cmds.rename(temporary, _guide_name(resolved.character)))
            temporary = ""
        return RootGuideAsset(
            node,
            record.record_id,
            character_identity,
            metadata_for_record(node, record, required=True),
        )
    except Exception:
        if temporary and cmds.objExists(temporary):
            cmds.delete(temporary)
        raise


def metadata_for(guide: str) -> dict:
    """Return holistic schema metadata (use metadata_for_record for Clip data)."""

    return _all_metadata(require_guide(guide))


def metadata_for_record(guide: str, record_or_id, required=True) -> dict:
    guide = require_guide(guide)
    record_id = _record_id(record_or_id)
    payload = _all_metadata(guide)
    if _schema(guide) < GUIDE_SCHEMA_VERSION:
        legacy_id = str(payload.get("record_id") or cmds.getAttr(f"{guide}.{GUIDE_RECORD_ATTR}") or "")
        segment = payload if legacy_id == record_id else {}
    else:
        segment = payload.get("segments", {}).get(record_id, {})
    if required and not segment:
        raise RootGuideError(
            f"Root Motion Guide has no extracted segment for Clip {record_id}."
        )
    return dict(segment)


def curve_signature(
    guide: str,
    start: float | None = None,
    end: float | None = None,
) -> str:
    """Hash stable, authored Guide curve semantics for one Clip range.

    Automatic tangent angles and weights can change in their last binary
    digits after an otherwise lossless native curve operation.  They remain in
    the fingerprint after numerical normalization, so meaningful in-range
    curve-shape edits are still detected alongside authored Fixed tangent data.
    The first incoming and last outgoing tangent sides are excluded from a
    range-scoped signature because they cannot affect values inside that range.
    """

    return _curve_signature(guide, start, end, stable=True)


def legacy_curve_signature(
    guide: str,
    start: float | None = None,
    end: float | None = None,
) -> str:
    """Return the schema-1 exact-float signature used by existing scenes."""

    return _curve_signature(guide, start, end, stable=False)


def signature_matches(
    guide: str,
    expected: str,
    start: float | None = None,
    end: float | None = None,
) -> bool:
    """Match current stable signatures and legacy exact scene fingerprints."""

    expected = str(expected or "")
    if not expected:
        return False
    return expected in {
        curve_signature(guide, start, end),
        legacy_curve_signature(guide, start, end),
    }


def _curve_signature(
    guide: str,
    start: float | None,
    end: float | None,
    *,
    stable: bool,
) -> str:
    """Build either the stable schema-2 or historical exact payload."""

    guide = require_guide(guide)
    payload = {}
    time_range = (float(start), float(end)) if start is not None and end is not None else None
    for channel in GUIDE_CHANNELS:
        plug = f"{guide}.{channel}"
        query = {"query": True}
        if time_range is not None:
            query["time"] = time_range
        times = cmds.keyframe(plug, timeChange=True, **query) or []
        values = cmds.keyframe(plug, valueChange=True, **query) or []
        item = {
            "times": [_signature_float(value, stable) for value in times],
            "values": [_signature_float(value, stable) for value in values],
        }
        if times:
            tangent_query = {"query": True}
            if time_range is not None:
                tangent_query["time"] = time_range
            in_types = cmds.keyTangent(plug, inTangentType=True, **tangent_query) or []
            out_types = cmds.keyTangent(plug, outTangentType=True, **tangent_query) or []
            item["in_type"] = list(in_types)
            item["out_type"] = list(out_types)
            if stable and time_range is not None:
                # These two tangent sides point outside the Clip-owned range
                # and cannot change any value sampled by Bake.  Maya may
                # reconstruct their weighted handles on .ma reopen (observed
                # Start inWeight 8.0 -> 0.0), so fingerprinting them creates a
                # false Stale without representing an authored in-range edit.
                if item["in_type"]:
                    item["in_type"][0] = "outside-range"
                if item["out_type"]:
                    item["out_type"][-1] = "outside-range"
            if any(str(value).lower() == "fixed" for value in (*in_types, *out_types)):
                in_angles = cmds.keyTangent(plug, inAngle=True, **tangent_query) or []
                out_angles = cmds.keyTangent(plug, outAngle=True, **tangent_query) or []
                if stable:
                    item["in_angle"] = [
                        _signature_float(angle, True) for angle in in_angles
                    ]
                    item["out_angle"] = [
                        _signature_float(angle, True) for angle in out_angles
                    ]
                    if time_range is not None:
                        if item["in_angle"]:
                            item["in_angle"][0] = None
                        if item["out_angle"]:
                            item["out_angle"][-1] = None
                else:
                    item["in_angle"] = in_angles
                    item["out_angle"] = out_angles
        curves = cmds.listConnections(plug, source=True, destination=False, type="animCurve") or []
        if len(curves) == 1:
            curve = curves[0]
            item["pre_infinity"] = cmds.getAttr(curve + ".preInfinity")
            item["post_infinity"] = cmds.getAttr(curve + ".postInfinity")
            weighted_query = {"query": True, "weightedTangents": True}
            if time_range is not None:
                weighted_query["time"] = time_range
            weighted = cmds.keyTangent(plug, **weighted_query) or []
            item["weighted"] = [bool(value) for value in weighted] if stable else weighted
            if any(bool(value) for value in weighted):
                weight_query = {"query": True}
                if time_range is not None:
                    weight_query["time"] = time_range
                in_weights = cmds.keyTangent(plug, inWeight=True, **weight_query) or []
                out_weights = cmds.keyTangent(plug, outWeight=True, **weight_query) or []
                if stable:
                    item["in_weight"] = [
                        _signature_float(weight, True) for weight in in_weights
                    ]
                    item["out_weight"] = [
                        _signature_float(weight, True) for weight in out_weights
                    ]
                    if time_range is not None:
                        if item["in_weight"]:
                            item["in_weight"][0] = None
                        if item["out_weight"]:
                            item["out_weight"][-1] = None
                else:
                    item["in_weight"] = in_weights
                    item["out_weight"] = out_weights
        payload[channel] = item
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _signature_float(value, stable: bool) -> float:
    value = float(value)
    if not stable:
        return value
    result = round(value, SIGNATURE_DECIMAL_PLACES)
    return 0.0 if result == 0.0 else result


def is_artist_modified(guide: str, record_or_id=None) -> bool:
    if record_or_id is not None:
        segment = metadata_for_record(guide, record_or_id, required=False)
        extracted = str(segment.get("extracted_signature", ""))
        return bool(
            extracted
            and not signature_matches(
                guide, extracted, segment.get("start"), segment.get("end")
            )
        )
    payload = _all_metadata(require_guide(guide))
    segments = payload.get("segments", {})
    if segments:
        return any(is_artist_modified(guide, record_id) for record_id in segments)
    extracted = str(payload.get("extracted_signature", ""))
    return bool(extracted and not signature_matches(guide, extracted))


def state(manager: clip_manager.ClipManager, record_or_id) -> RootGuideState:
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    try:
        guide = guide_for_record(record)
    except RootGuideError as exc:
        return RootGuideState(GUIDE_STATE_INVALID, "Invalid", str(exc))
    if not guide or not has_segment(guide, record):
        return RootGuideState(
            GUIDE_STATE_MISSING,
            "—",
            "This Clip has not been extracted into the Character Root Motion Guide.",
            guide,
        )
    try:
        resolved = manager.resolve(record)
        metadata = metadata_for_record(guide, record)
        expected = {
            "character_identity": character_export.character_identity(resolved.character),
            "generator_uuid": clip_manager.node_uuid(resolved.generator),
            "action_style_uuid": clip_manager.node_uuid(resolved.action_style),
            "visualization_uuid": clip_manager.node_uuid(_visualization_for_generator(resolved.generator)),
            "start": float(record.start_frame),
            "end": float(record.end_frame),
        }
        for key, value in expected.items():
            actual = metadata.get(key)
            if isinstance(value, float):
                if abs(float(actual) - value) > TIME_TOLERANCE:
                    raise RootGuideError(f"Guide source differs from Clip ({key}).")
            elif str(actual) != str(value):
                raise RootGuideError(f"Guide source differs from Clip ({key}).")
        try:
            from . import jump_root

            timing = clip_manager.clip_timing(record.start_frame, record.end_frame)
            current_intent = [
                list(item)
                for item in jump_root.jump_intent_fingerprint(
                    resolved.action_style, timing.reserved_start, timing.reserved_end
                )
            ]
            if list(metadata.get("jump_intent", []) or []) != current_intent:
                raise RootGuideError("Jump Action Tag intent changed after Root Motion extraction.")
        except jump_root.JumpAutomaticUnavailable:
            pass
        modified = is_artist_modified(guide, record)
        if bool(metadata.get("stale")):
            return RootGuideState(
                GUIDE_STATE_STALE,
                "Stale",
                str(metadata.get("stale_reason") or "Generated source changed after Extract."),
                guide,
                modified,
            )
        return RootGuideState(
            GUIDE_STATE_CURRENT,
            "Modified" if modified else "Extracted",
            (
                "This Clip segment contains Maya-native manual curve edits and is the current Bake truth."
                if modified
                else "This Clip segment matches the last automatic extraction."
            ),
            guide,
            modified,
        )
    except Exception as exc:
        return RootGuideState(GUIDE_STATE_STALE, "Stale", str(exc), guide)


def mark_stale(record_or_id, reason: str) -> bool:
    guide = guide_for_record(record_or_id)
    if not guide:
        return False
    record_id = _record_id(record_or_id)
    payload = _all_metadata(guide)
    segment = payload.get("segments", {}).get(record_id)
    if not segment:
        return False
    segment["source_revision"] = int(segment.get("source_revision", 0) or 0) + 1
    segment["stale"] = True
    segment["stale_reason"] = str(reason)
    _set_metadata(guide, payload)
    return True


def set_visibility(guide: str, visible: bool):
    if guide and cmds.objExists(guide + ".visibility"):
        # Status refresh must not append an undo item for an unchanged value.
        if bool(cmds.getAttr(guide + ".visibility")) != bool(visible):
            cmds.setAttr(guide + ".visibility", bool(visible))


def set_all_visibility(visible: bool, except_guide: str = ""):
    target_uuid = (cmds.ls(except_guide, uuid=True) or [""])[0] if except_guide else ""
    for guide in find_guides():
        same = target_uuid and (cmds.ls(guide, uuid=True) or [""])[0] == target_uuid
        set_visibility(guide, bool(visible and same))


def delete_for_record(record_or_id) -> bool:
    """Remove one Clip's keys/metadata but preserve the Character Guide node."""

    guide = guide_for_record(record_or_id)
    if not guide:
        return False
    record_id = _record_id(record_or_id)
    payload = _all_metadata(guide)
    segment = payload.get("segments", {}).get(record_id)
    if not segment:
        return False
    start, end = float(segment["start"]), float(segment["end"])
    cmds.cutKey(guide, attribute=list(GUIDE_CHANNELS), time=(start, end), clear=True)
    del payload["segments"][record_id]
    _set_metadata(guide, payload)
    return True


def simplify_selected_range(manager: clip_manager.ClipManager, record_or_id) -> SimplifyResult:
    """Run Maya's native dense filterCurve simplify on selected Guide curves."""

    from . import pose_keys

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    guide = guide_for_record(record, required=True)
    if not has_segment(guide, record):
        raise RootGuideError("Extract Root Motion for this Clip before Simplify Range.")
    selected_range = pose_keys.time_slider_selection_range()
    if selected_range is None:
        raise RootGuideError("Shift-select an explicit Time Slider range first.")
    start, end = map(float, selected_range)
    if start < float(record.start_frame) - TIME_TOLERANCE or end > float(record.end_frame) + TIME_TOLERANCE:
        raise RootGuideError(
            "Simplify Range must stay entirely inside the selected Clip output range."
        )
    curves = tuple(sorted(set(cmds.keyframe(query=True, selected=True, name=True) or [])))
    if not curves:
        raise RootGuideError("Select Root Motion Guide keys in the Graph Editor first.")
    allowed = set()
    for channel in GUIDE_CHANNELS:
        allowed.update(
            cmds.listConnections(
                f"{guide}.{channel}", source=True, destination=False, type="animCurve"
            ) or []
        )
    invalid = [curve for curve in curves if curve not in allowed]
    if invalid:
        raise RootGuideError(
            "Simplify Range only accepts selected curves from the active Root Motion Guide: "
            + ", ".join(invalid)
        )
    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Simplify Root Motion Range")
    try:
        cmds.filterCurve(
            list(curves), filter="simplify", startTime=start, endTime=end
        )
        from . import root_motion

        root_motion.mark_bake_stale(
            manager,
            record,
            reason="Root Motion Guide range was simplified after Bake.",
        )
    finally:
        cmds.undoInfo(closeChunk=True)
    try:
        trails = cmds.listConnections(guide, type="motionTrail") or []
        if trails:
            cmds.dgdirty(trails)
    except Exception:
        pass
    return SimplifyResult(guide, record.record_id, start, end, curves)


def require_guide(guide: str) -> str:
    guide = _long(guide)
    if not _is_guide(guide):
        raise RootGuideError(f"Not an Extended Root Motion Guide: {guide}")
    return guide


def character_for_guide(guide: str) -> str:
    guide = require_guide(guide)
    character = _character_from_guide(guide)
    if not character:
        raise RootGuideError(f"Root Motion Guide Character is missing: {guide}")
    return character


def _initialize_guide(node: str, character_identity: str, character: str):
    _add_bool(node, GUIDE_MARKER_ATTR, True)
    _add_long(node, GUIDE_SCHEMA_ATTR, GUIDE_SCHEMA_VERSION)
    _add_string(node, GUIDE_RECORD_ATTR, "")
    _add_string(node, GUIDE_CHARACTER_ID_ATTR, str(character_identity))
    _add_string(node, GUIDE_METADATA_ATTR, "{}")
    if not cmds.attributeQuery(GUIDE_CHARACTER_MESSAGE_ATTR, node=node, exists=True):
        cmds.addAttr(node, longName=GUIDE_CHARACTER_MESSAGE_ATTR, attributeType="message")
    _connect_owner(node, GUIDE_CHARACTER_MESSAGE_ATTR, character)
    for channel in ("rotateX", "rotateZ", "scaleX", "scaleY", "scaleZ"):
        cmds.setAttr(f"{node}.{channel}", lock=True, keyable=False, channelBox=False)
    cmds.setAttr(node + ".visibility", keyable=False, channelBox=False)
    for shape in cmds.listRelatives(node, shapes=True, fullPath=True) or []:
        if cmds.nodeType(shape) == "locator":
            for axis in "XYZ":
                cmds.setAttr(f"{shape}.localScale{axis}", 6.0)


def _key_samples(node: str, samples: tuple[GuideSample, ...]):
    for sample in samples:
        values = (*sample.translate, sample.yaw_degrees)
        for channel, value in zip(GUIDE_CHANNELS, values):
            cmds.setKeyframe(node, attribute=channel, time=sample.time, value=value)


def _validate_samples(samples: tuple[GuideSample, ...]):
    previous = None
    for sample in samples:
        values = (*sample.translate, sample.yaw_degrees, sample.time)
        if not all(math.isfinite(float(value)) for value in values):
            raise RootGuideError("Root Motion Guide samples contain non-finite values.")
        if previous is not None and sample.time <= previous:
            raise RootGuideError("Root Motion Guide sample times are not strictly increasing.")
        previous = sample.time


def _validate_keyed_samples(node: str, samples: tuple[GuideSample, ...]):
    for sample in samples:
        for channel, expected in zip(GUIDE_CHANNELS, (*sample.translate, sample.yaw_degrees)):
            actual = cmds.getAttr(f"{node}.{channel}", time=sample.time)
            if not math.isfinite(float(actual)) or abs(float(actual) - float(expected)) > 1.0e-8:
                raise RootGuideError(
                    f"Root Motion Guide key validation failed: {node}.{channel} at {sample.time:g}."
                )


def _migrate_legacy_guides(character: str, holistic: str, legacy: list[str]) -> str:
    """Merge strictly owned schema-1 Guide ranges into one stable locator."""

    identity = character_export.character_identity(character)
    legacy = sorted(set(_long(node) for node in legacy))
    keeper = _long(holistic) if holistic else legacy[0]
    sources = [node for node in legacy if not _same_node(node, keeper)]
    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Migrate Root Motion Guide")
    chunk_open = True
    try:
        if not holistic:
            old_payload = _all_metadata(keeper)
            _upgrade_guide_attrs(keeper, identity, character)
            payload = {
                "guide_schema": GUIDE_SCHEMA_VERSION,
                "character_identity": identity,
                "segments": {},
            }
            record_id = str(old_payload.get("record_id") or "")
            if record_id:
                payload["segments"][record_id] = _legacy_segment(old_payload, record_id, identity)
            _set_metadata(keeper, payload)
        else:
            payload = _all_metadata(keeper)

        for source in sources:
            source_payload = _all_metadata(source)
            record_id = str(
                source_payload.get("record_id")
                or cmds.getAttr(f"{source}.{GUIDE_RECORD_ATTR}")
                or ""
            )
            if not record_id:
                raise RootGuideError(f"Legacy Guide has no Clip record identity: {source}")
            segment = _legacy_segment(source_payload, record_id, identity)
            start, end = float(segment["start"]), float(segment["end"])
            before = curve_signature(source, start, end)
            _copy_range_keys(source, keeper, start, end)
            after = curve_signature(keeper, start, end)
            if before != after:
                raise RootGuideError(
                    f"Legacy Root Motion Guide tangent/key migration did not validate: {source}"
                )
            payload.setdefault("segments", {})[record_id] = segment
        _upgrade_guide_attrs(keeper, identity, character)
        _set_metadata(keeper, payload)
        desired = _guide_name(character)
        if keeper.rsplit("|", 1)[-1] != desired:
            keeper = _long(cmds.rename(keeper, desired))
        for source in sources:
            if cmds.objExists(source):
                cmds.delete(source)
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        return keeper
    except Exception:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
            try:
                cmds.undo()
            except Exception:
                pass
        raise


def _copy_range_keys(source: str, destination: str, start: float, end: float):
    for channel in GUIDE_CHANNELS:
        source_plug = f"{source}.{channel}"
        destination_plug = f"{destination}.{channel}"
        times = cmds.keyframe(source_plug, query=True, time=(start, end), timeChange=True) or []
        values = cmds.keyframe(source_plug, query=True, time=(start, end), valueChange=True) or []
        if not times:
            continue
        cmds.cutKey(destination_plug, time=(start, end), clear=True)
        in_types = cmds.keyTangent(source_plug, query=True, time=(start, end), inTangentType=True) or []
        out_types = cmds.keyTangent(source_plug, query=True, time=(start, end), outTangentType=True) or []
        in_angles = cmds.keyTangent(source_plug, query=True, time=(start, end), inAngle=True) or []
        out_angles = cmds.keyTangent(source_plug, query=True, time=(start, end), outAngle=True) or []
        in_weights = cmds.keyTangent(source_plug, query=True, time=(start, end), inWeight=True) or []
        out_weights = cmds.keyTangent(source_plug, query=True, time=(start, end), outWeight=True) or []
        weighted = cmds.keyTangent(source_plug, query=True, time=(start, end), weightedTangents=True) or []
        for index, (time, value) in enumerate(zip(times, values)):
            cmds.setKeyframe(destination_plug, time=time, value=value)
            kwargs = {
                "edit": True,
                "time": (time, time),
                "inTangentType": in_types[index],
                "outTangentType": out_types[index],
            }
            if str(in_types[index]).lower() == "fixed":
                kwargs["inAngle"] = in_angles[index]
            if str(out_types[index]).lower() == "fixed":
                kwargs["outAngle"] = out_angles[index]
            if index < len(weighted) and weighted[index]:
                cmds.keyTangent(destination_plug, edit=True, weightedTangents=True)
                kwargs["inWeight"] = in_weights[index]
                kwargs["outWeight"] = out_weights[index]
            cmds.keyTangent(destination_plug, **kwargs)
        source_curves = cmds.listConnections(source_plug, source=True, destination=False, type="animCurve") or []
        destination_curves = cmds.listConnections(destination_plug, source=True, destination=False, type="animCurve") or []
        if len(source_curves) == 1 and len(destination_curves) == 1:
            cmds.setAttr(destination_curves[0] + ".preInfinity", cmds.getAttr(source_curves[0] + ".preInfinity"))
            cmds.setAttr(destination_curves[0] + ".postInfinity", cmds.getAttr(source_curves[0] + ".postInfinity"))


def _legacy_segment(payload: dict, record_id: str, identity: str) -> dict:
    segment = dict(payload)
    segment.update(
        {
            "guide_schema": GUIDE_SCHEMA_VERSION,
            "record_id": record_id,
            "character_identity": identity,
        }
    )
    return segment


def _upgrade_guide_attrs(node: str, identity: str, character: str):
    _add_long(node, GUIDE_SCHEMA_ATTR, GUIDE_SCHEMA_VERSION)
    _add_string(node, GUIDE_RECORD_ATTR, "")
    _add_string(node, GUIDE_CHARACTER_ID_ATTR, identity)
    if not cmds.attributeQuery(GUIDE_CHARACTER_MESSAGE_ATTR, node=node, exists=True):
        cmds.addAttr(node, longName=GUIDE_CHARACTER_MESSAGE_ATTR, attributeType="message")
    _connect_owner(node, GUIDE_CHARACTER_MESSAGE_ATTR, character)


def _guides_for_identity(identity: str) -> tuple[list[str], list[str]]:
    holistic, legacy = [], []
    for node in find_guides():
        try:
            if str(cmds.getAttr(f"{node}.{GUIDE_CHARACTER_ID_ATTR}") or "") != identity:
                continue
            owner = _character_from_guide(node)
            if (
                not owner
                or character_export.character_identity(owner) != identity
            ):
                continue
            (holistic if _schema(node) >= GUIDE_SCHEMA_VERSION else legacy).append(node)
        except Exception:
            continue
    return sorted(holistic), sorted(legacy)


def _all_metadata(guide: str) -> dict:
    try:
        payload = json.loads(cmds.getAttr(f"{guide}.{GUIDE_METADATA_ATTR}") or "{}")
    except Exception as exc:
        raise RootGuideError(f"Root Motion Guide metadata is invalid: {guide}") from exc
    if not isinstance(payload, dict):
        raise RootGuideError(f"Root Motion Guide metadata is not an object: {guide}")
    return payload


def _set_metadata(guide: str, metadata: dict):
    cmds.setAttr(
        f"{guide}.{GUIDE_METADATA_ATTR}",
        json.dumps(metadata, sort_keys=True, separators=(",", ":")),
        type="string",
    )


def _connect_owner(node: str, attr: str, owner: str):
    if not owner or not cmds.objExists(owner):
        raise RootGuideError(f"Root Motion Guide owner is missing: {owner}")
    destination = f"{node}.{attr}"
    old = cmds.listConnections(destination, source=True, destination=False, plugs=True) or []
    for plug in old:
        if cmds.isConnected(plug, destination):
            cmds.disconnectAttr(plug, destination)
    cmds.connectAttr(owner + ".message", destination, force=True)


def _character_from_guide(guide: str) -> str:
    if not cmds.attributeQuery(GUIDE_CHARACTER_MESSAGE_ATTR, node=guide, exists=True):
        return ""
    values = cmds.listConnections(
        f"{guide}.{GUIDE_CHARACTER_MESSAGE_ATTR}", source=True, destination=False
    ) or []
    for node in values:
        if cmds.objExists(node) and cmds.nodeType(node) == clip_manager.CHARACTER_NODE_TYPE:
            return _long(node)
    return ""


def _visualization_for_generator(generator: str) -> str:
    from . import generator_management

    node = generator_management.generator_visualization(generator)
    if not node:
        raise RootGuideError("Generator has no connected Visualization.")
    return _long(node)


def _schema(node: str) -> int:
    try:
        return int(cmds.getAttr(f"{node}.{GUIDE_SCHEMA_ATTR}") or 0)
    except Exception:
        return 0


def _is_guide(node: str) -> bool:
    if not node or not cmds.objExists(node) or cmds.nodeType(node) != "transform":
        return False
    for attr in (GUIDE_MARKER_ATTR, GUIDE_SCHEMA_ATTR, GUIDE_CHARACTER_ID_ATTR, GUIDE_METADATA_ATTR):
        if not cmds.attributeQuery(attr, node=node, exists=True):
            return False
    try:
        return bool(cmds.getAttr(f"{node}.{GUIDE_MARKER_ATTR}"))
    except Exception:
        return False


def _guide_name(character: str) -> str:
    base = str(character).split("|")[-1].split(":")[-1]
    safe = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or "Character"
    return f"MME_{safe[:48]}_RootMotionGuide"


def _record_id(record_or_id) -> str:
    return str(record_or_id.record_id) if hasattr(record_or_id, "record_id") else str(record_or_id)


def _merge_ranges(ranges):
    ranges = sorted((min(a, b), max(a, b)) for a, b in ranges)
    merged = []
    for start, end in ranges:
        if merged and start <= merged[-1][1] + TIME_TOLERANCE:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _same_node(left: str, right: str) -> bool:
    left_uuid = cmds.ls(left, uuid=True) or []
    right_uuid = cmds.ls(right, uuid=True) or []
    return bool(left_uuid and right_uuid and left_uuid[0] == right_uuid[0])


def _add_bool(node: str, attr: str, value: bool):
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, longName=attr, attributeType="bool")
    cmds.setAttr(f"{node}.{attr}", bool(value))


def _add_long(node: str, attr: str, value: int):
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, longName=attr, attributeType="long")
    cmds.setAttr(f"{node}.{attr}", int(value))


def _add_string(node: str, attr: str, value: str):
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, longName=attr, dataType="string")
    cmds.setAttr(f"{node}.{attr}", str(value), type="string")


def _long(node: str | None) -> str:
    if not node:
        return ""
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else str(node)
