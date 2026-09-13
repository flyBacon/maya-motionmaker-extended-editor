"""Cheap Clip-aware preflight around Maya's native MotionMaker clipboard.

The clipboard and paste implementation remain Autodesk-owned. Extended only
tracks its own copy metadata, calculates explicit/Smart copy ranges, verifies
that a fixed Stock-Back paste fits the selected Clip, then calls native paste.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import uuid

import maya.cmds as cmds

from . import character_export, clip_manager, undo_safety


INITIAL_POSE_MARKER_ATTR = "motionMakerExtendedInitialPose"
INITIAL_POSE_SCHEMA_ATTR = "motionMakerExtendedInitialPoseSchema"
INITIAL_POSE_CHARACTER_ATTR = "motionMakerExtendedSourceCharacterIdentity"
INITIAL_POSE_DATA_ATTR = "motionMakerExtendedInitialPoseJson"
INITIAL_POSE_SCHEMA = 1
TIME_TOLERANCE = 1.0e-4
PLACEMENT_ALL_ON_PATH = "all_on_path"
PLACEMENT_RELATIVE_TO_ANCHOR = "relative_to_anchor"


class PoseKeysError(clip_manager.ClipManagerError):
    pass


@dataclass(frozen=True)
class ClipboardMetadata:
    frame_count: int
    source_start: float
    source_end: float
    definition_key: str


@dataclass(frozen=True)
class ClipboardStatus:
    state: str
    label: str
    detail: str
    compatible: bool
    frame_count: int | None = None
    extended_owned: bool = False


@dataclass(frozen=True)
class CopyPlan:
    enabled: bool
    start: float | None
    end: float | None
    frame_count: int
    label: str
    detail: str


@dataclass(frozen=True)
class PastePlan:
    enabled: bool
    label: str
    detail: str
    current_time: float | None = None
    destination_start: float | None = None
    destination_end: float | None = None
    total_frames: int = 0
    allowed_start: float | None = None
    allowed_end: float | None = None


@dataclass(frozen=True)
class DeleteKeysResult:
    character: str
    start: float
    end: float
    plug_count: int
    removed_key_count: int


_extended_clipboard: ClipboardMetadata | None = None


def reset_runtime_clipboard_metadata():
    global _extended_clipboard
    _extended_clipboard = None


def character_definition_key(character: str) -> str:
    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    character_type = _motion_maker_info(character, "character")
    definition_file = _motion_maker_info(character, "chardef_file")
    return "|".join(
        (
            str(character_type[0]) if character_type else "",
            str(definition_file[0]) if definition_file else "",
        )
    )


def clipboard_status(character: str) -> ClipboardStatus:
    """Return native compatibility/count; claim source range only for Extended."""

    global _extended_clipboard
    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    values = _motion_maker_info(character, "valid_clip")
    native_count = int(values[0]) if values else 0
    definition = character_definition_key(character)
    if _extended_clipboard is not None:
        if _extended_clipboard.definition_key != definition:
            return ClipboardStatus(
                "incompatible",
                "Clipboard: Incompatible",
                "The Extended-created clipboard belongs to another Character definition.",
                False,
                _extended_clipboard.frame_count,
                True,
            )
        if native_count == _extended_clipboard.frame_count and native_count > 0:
            noun = "pose" if native_count == 1 else "poses"
            return ClipboardStatus(
                "known",
                f"Clipboard: {native_count} {noun}",
                f"Extended copy {_fmt(_extended_clipboard.source_start)}–"
                f"{_fmt(_extended_clipboard.source_end)} ({native_count} inclusive frames).",
                True,
                native_count,
                True,
            )
        # A differing native count proves that Stock/another caller replaced it.
        _extended_clipboard = None

    if native_count > 0:
        noun = "pose" if native_count == 1 else "poses"
        return ClipboardStatus(
            "external",
            f"Clipboard: {native_count} {noun}",
            "A compatible external/Stock MotionMaker clipboard exists. Maya "
            f"reports {native_count} pose{'s' if native_count != 1 else ''}; "
            "Extended does not claim its source range or ownership.",
            True,
            native_count,
            False,
        )
    if _another_scene_character_has_valid_clip(character):
        return ClipboardStatus(
            "incompatible",
            "Clipboard: Incompatible",
            "The native clipboard is valid for another Character definition.",
            False,
        )
    return ClipboardStatus(
        "empty",
        "Clipboard: Empty",
        "Maya reports no compatible MotionMaker clipboard for this Character.",
        False,
    )


def time_slider_selection_range() -> tuple[float, float] | None:
    """Return Stock MotionMaker's inclusive highlighted Time Slider range.

    Maya's raw ``timeControl(rangeArray=True)`` upper value is exclusive, but
    Stock MotionMaker does not consume that raw array. It queries the inclusive
    playbackOptions selectionStartTime/selectionEndTime pair; Extended follows
    the exact same shipped route to avoid an off-by-one conversion.
    """

    if not cmds.playbackOptions(query=True, selectionVisible=True):
        return None
    start = float(cmds.playbackOptions(query=True, selectionStartTime=True))
    end = float(cmds.playbackOptions(query=True, selectionEndTime=True))
    if end < start - TIME_TOLERANCE:
        return None
    return start, end


def copy_selection_plan(current_time: float | None = None) -> CopyPlan:
    selected = time_slider_selection_range()
    if selected is None:
        current = float(
            cmds.currentTime(query=True) if current_time is None else current_time
        )
        return CopyPlan(
            True,
            current,
            current,
            1,
            "Copy Selection",
            f"Copy pose at frame {_fmt(current)} (no highlighted Time Slider range).",
        )
    start, end = selected
    count = _inclusive_frame_count(start, end)
    return CopyPlan(
        True,
        start,
        end,
        count,
        "Copy Selection",
        f"Copy selected frames {_fmt(start)}–{_fmt(end)} ({count} "
        f"pose{'s' if count != 1 else ''}) exactly.",
    )


def copy_selection(
    manager: clip_manager.ClipManager, record_or_id
) -> ClipboardMetadata:
    plan = copy_selection_plan()
    return _copy_range(manager, record_or_id, plan.start, plan.end)


def smart_copy_plan(
    manager: clip_manager.ClipManager,
    record_or_id,
    current_time: float | None = None,
) -> CopyPlan:
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    current = float(cmds.currentTime(query=True) if current_time is None else current_time)
    timing = manager.timing(record)
    if not _inside(current, timing.reserved_start, timing.reserved_end):
        return CopyPlan(
            False,
            None,
            None,
            0,
            "Copy Poses",
            f"Current frame {_fmt(current)} is outside Clip context "
            f"{_fmt(timing.reserved_start)}–{_fmt(timing.reserved_end)}.",
        )
    context = float(clip_manager.context_frames())
    lower_bound = (
        timing.reserved_start
        if current <= record.start_frame
        else float(record.start_frame)
    )
    # Intentional inclusive policy: C historical frames plus Current = C+1
    # poses. Keep the latest history nearest the anchor, never the earliest C+1.
    start = max(float(lower_bound), current - context)
    count = _inclusive_frame_count(start, current)
    maximum = _inclusive_frame_count(current - context, current)
    return CopyPlan(
        True,
        start,
        current,
        count,
        f"Copy Poses {_fmt(start)}–{_fmt(current)}",
        f"Copy MotionMaker poses {_fmt(start)}–{_fmt(current)} ({count} inclusive "
        f"pose{'s' if count != 1 else ''}). Maximum smart copy: {maximum} poses = "
        f"one second of history + Current at {_fmt(clip_manager.scene_fps())} fps.",
    )


def copy_poses(
    manager: clip_manager.ClipManager,
    record_or_id,
    current_time: float | None = None,
) -> ClipboardMetadata:
    """Run Smart Copy at an explicit anchor or the current Maya frame."""

    plan = smart_copy_plan(manager, record_or_id, current_time=current_time)
    if not plan.enabled or plan.start is None or plan.end is None:
        raise PoseKeysError(plan.detail)
    return _copy_range(manager, record_or_id, plan.start, plan.end)


def smart_paste_plan(
    manager: clip_manager.ClipManager,
    record_or_id,
    current_time: float | None = None,
) -> PastePlan:
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    current = float(cmds.currentTime(query=True) if current_time is None else current_time)
    timing = manager.timing(record)
    status = clipboard_status(resolved.character)
    if not status.compatible:
        return _disabled_paste("Smart Paste", status.detail)
    if status.frame_count is None:
        return _disabled_paste(
            "Smart Paste",
            "Clipboard pose count is unavailable; use Autodesk's Stock Key menu.",
        )
    total = int(status.frame_count)
    if total <= 0:
        return _disabled_paste("Smart Paste", "MotionMaker clipboard is empty.")
    destination_end = current
    destination_start = current - float(total - 1)
    label = "Paste Pose" if total == 1 else f"Paste {total} Poses"
    detail = (
        f"Destination: frames {_fmt(destination_start)}–{_fmt(destination_end)}. "
        "Anchor Point: Back (clipboard ends at Current)."
    )
    if destination_start < timing.reserved_start - TIME_TOLERANCE:
        return _disabled_paste(
            label,
            f"{total} poses require frames {_fmt(destination_start)}–"
            f"{_fmt(destination_end)}. Selected Clip begins at frame "
            f"{_fmt(timing.reserved_start)}; native paste is not called.",
        )
    if destination_end > timing.reserved_end + TIME_TOLERANCE:
        return _disabled_paste(
            label,
            f"{total} poses require frames {_fmt(destination_start)}–"
            f"{_fmt(destination_end)}. Selected Clip ends at frame "
            f"{_fmt(timing.reserved_end)}; native paste is not called.",
        )
    return PastePlan(
        True,
        label,
        detail,
        current_time=current,
        destination_start=destination_start,
        destination_end=destination_end,
        total_frames=total,
        allowed_start=timing.reserved_start,
        allowed_end=timing.reserved_end,
    )


def smart_paste(
    manager,
    record_or_id,
    placement=PLACEMENT_ALL_ON_PATH,
    current_time: float | None = None,
):
    """Run Smart Paste at an explicit Back anchor or the current Maya frame."""

    plan = smart_paste_plan(
        manager, record_or_id, current_time=current_time
    )
    return _execute_paste(manager, record_or_id, plan, placement)


def native_paste_mode(placement: str) -> str:
    """Return the exact Stock Back + placement native command string.

    Shipped mapping: Back -> ``back``; All on Path -> ``single``;
    Relative to Anchor Point -> ``group``.
    """

    if placement == PLACEMENT_ALL_ON_PATH:
        return "paste:back:single"
    if placement == PLACEMENT_RELATIVE_TO_ANCHOR:
        return "paste:back:group"
    raise PoseKeysError(f"Unknown MotionMaker paste placement: {placement}")


def delete_clip_keys(manager, record_or_id) -> DeleteKeysResult:
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    timing = manager.timing(record)
    plugs = character_joint_plugs(resolved.character)
    before = sum(_key_count(plug, timing.reserved_start, timing.reserved_end) for plug in plugs)
    state = _scene_state()
    chunk_name = "MotionMaker Extended Delete Clip Keys"
    cmds.undoInfo(openChunk=True, chunkName=chunk_name)
    chunk_open = True
    try:
        if plugs:
            cmds.cutKey(
                plugs,
                time=(timing.reserved_start, timing.reserved_end),
                clear=True,
            )
    except Exception:
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        _undo_named_chunk(chunk_name)
        raise
    finally:
        if chunk_open:
            # State restoration belongs to the same user-visible operation, so
            # one Ctrl+Z reaches the named key edit rather than first undoing a
            # bookkeeping currentTime/selection command.
            _restore_scene_state(state)
            cmds.undoInfo(closeChunk=True)
        else:
            _restore_scene_state(state)
    return DeleteKeysResult(
        resolved.character,
        timing.reserved_start,
        timing.reserved_end,
        len(plugs),
        before,
    )


def ensure_initial_pose_snapshot(character: str):
    """Capture a fresh unanimated Character once; never overwrite later animation."""

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    existing = _find_initial_pose_node(character)
    if existing:
        return existing
    plugs = character_joint_plugs(character)
    if any(_key_count(plug) for plug in plugs):
        return ""
    joint_values: dict[str, dict[str, float]] = {}
    for plug in plugs:
        node, attribute = plug.rsplit(".", 1)
        node_uuid = clip_manager.node_uuid(node)
        joint_values.setdefault(node_uuid, {})[attribute] = float(cmds.getAttr(plug))
    payload = {
        "schema": INITIAL_POSE_SCHEMA,
        "character_identity": character_export.character_identity(character),
        "definition_key": character_definition_key(character),
        "joints": joint_values,
    }
    node = cmds.createNode(
        "network",
        name="motionMakerExtendedInitialPose_" + uuid.uuid4().hex[:8],
        skipSelect=True,
    )
    cmds.addAttr(node, longName=INITIAL_POSE_MARKER_ATTR, attributeType="bool")
    cmds.addAttr(node, longName=INITIAL_POSE_SCHEMA_ATTR, attributeType="long")
    cmds.addAttr(node, longName=INITIAL_POSE_CHARACTER_ATTR, dataType="string")
    cmds.addAttr(node, longName=INITIAL_POSE_DATA_ATTR, dataType="string")
    cmds.setAttr(node + "." + INITIAL_POSE_MARKER_ATTR, True)
    cmds.setAttr(node + "." + INITIAL_POSE_SCHEMA_ATTR, INITIAL_POSE_SCHEMA)
    cmds.setAttr(
        node + "." + INITIAL_POSE_CHARACTER_ATTR,
        character_export.character_identity(character),
        type="string",
    )
    cmds.setAttr(
        node + "." + INITIAL_POSE_DATA_ATTR,
        json.dumps(payload, sort_keys=True),
        type="string",
    )
    return node


def initial_pose_source(character: str) -> str:
    return (
        "fresh Character Initial Pose snapshot"
        if _find_initial_pose_node(character)
        else "joint bind/reference fallback (legacy Character)"
    )


def paste_initial_pose(manager, record_or_id):
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    timing = manager.timing(record)
    current = float(cmds.currentTime(query=True))
    if not _inside(current, timing.reserved_start, timing.reserved_end):
        raise PoseKeysError("Current frame is outside the selected Clip context.")
    snapshot = _load_initial_pose_snapshot(resolved.character)
    state = _scene_state()
    chunk_name = "MotionMaker Extended Paste Initial Pose"
    cmds.undoInfo(openChunk=True, chunkName=chunk_name)
    chunk_open = True
    try:
        if snapshot:
            plugs = []
            for joint_uuid, values in snapshot["joints"].items():
                joint = clip_manager.resolve_uuid(joint_uuid, "joint")
                if not joint:
                    raise PoseKeysError(
                        "Initial Pose joint identity is missing; rebuild the Character."
                    )
                for attribute, value in values.items():
                    plug = joint + "." + attribute
                    cmds.setAttr(plug, float(value))
                    plugs.append(plug)
            cmds.setKeyframe(plugs, time=current)
            source = "fresh Character snapshot"
        else:
            _paste_bind_reference_pose(resolved.character, current)
            source = "bind/reference fallback"
    except Exception:
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        _undo_named_chunk(chunk_name)
        raise
    finally:
        if chunk_open:
            _restore_scene_state(state)
            cmds.undoInfo(closeChunk=True)
        else:
            _restore_scene_state(state)
    return source


def character_joint_plugs(character: str) -> tuple[str, ...]:
    values = _motion_maker_info(character, "joint_plugs")
    return tuple(str(value) for value in values if cmds.objExists(str(value)))


def _copy_range(manager, record_or_id, start: float, end: float) -> ClipboardMetadata:
    global _extended_clipboard
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    count = _inclusive_frame_count(start, end)
    cmds.motionMaker(
        resolved.generator,
        sf=float(start),
        ef=float(end),
        clip="copy",
    )
    native = _motion_maker_info(resolved.character, "valid_clip")
    native_count = int(native[0]) if native else 0
    if native_count != count:
        raise PoseKeysError(
            f"Native clipboard contains {native_count} poses; expected {count}."
        )
    _extended_clipboard = ClipboardMetadata(
        count,
        float(start),
        float(end),
        character_definition_key(resolved.character),
    )
    return _extended_clipboard


def _execute_paste(manager, record_or_id, plan: PastePlan, placement: str):
    """Perform the fit-case as one native Stock-equivalent paste operation."""

    if not plan.enabled:
        raise PoseKeysError(plan.detail)
    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    chunk_name = "MotionMaker Extended Paste Clip Poses"
    previous_time = float(cmds.currentTime(query=True))
    cmds.undoInfo(openChunk=True, chunkName=chunk_name)
    chunk_open = True
    try:
        if (
            plan.current_time is not None
            and abs(previous_time - float(plan.current_time)) > TIME_TOLERANCE
        ):
            # MotionMaker accepts sf/ef on paste but ignores them; the shipped
            # implementation anchors Back placement at Maya currentTime.
            # Keep this native requirement inside the shared service so UI and
            # non-UI callers use the same copy/paste semantics.
            cmds.currentTime(float(plan.current_time), edit=True)
        cmds.motionMaker(resolved.generator, clip=native_paste_mode(placement))
    except Exception:
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        _undo_named_chunk(chunk_name)
        raise
    finally:
        try:
            if abs(float(cmds.currentTime(query=True)) - previous_time) > TIME_TOLERANCE:
                cmds.currentTime(previous_time, edit=True)
        except Exception:
            pass
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
    return plan


def _find_initial_pose_node(character: str) -> str:
    identity = character_export.character_identity(character)
    for node in cmds.ls(type="network", long=True) or []:
        if not cmds.attributeQuery(INITIAL_POSE_MARKER_ATTR, node=node, exists=True):
            continue
        try:
            if not cmds.getAttr(node + "." + INITIAL_POSE_MARKER_ATTR):
                continue
            if cmds.getAttr(node + "." + INITIAL_POSE_CHARACTER_ATTR) == identity:
                return node
        except Exception:
            continue
    return ""


def _load_initial_pose_snapshot(character: str):
    node = _find_initial_pose_node(character)
    if not node:
        return None
    try:
        data = json.loads(cmds.getAttr(node + "." + INITIAL_POSE_DATA_ATTR) or "")
    except Exception as exc:
        raise PoseKeysError(f"Initial Pose metadata is invalid: {exc}")
    if int(data.get("schema", 0)) != INITIAL_POSE_SCHEMA:
        raise PoseKeysError("Initial Pose metadata schema is unsupported.")
    if data.get("definition_key") != character_definition_key(character):
        raise PoseKeysError("Initial Pose Character definition is incompatible.")
    return data


def _paste_bind_reference_pose(character: str, time: float):
    joints = cmds.ls(_motion_maker_info(character, "joint_nodes"), long=True) or []
    if not joints:
        raise PoseKeysError("Character has no generated joints for Initial Pose fallback.")
    for joint in sorted(joints, key=lambda node: str(node).count("|")):
        if not cmds.attributeQuery("bindPose", node=joint, exists=True):
            raise PoseKeysError(f"Joint has no bind/reference matrix: {joint}")
        value = cmds.getAttr(joint + ".bindPose")
        if value and len(value) == 1 and isinstance(value[0], (list, tuple)):
            value = value[0]
        cmds.xform(joint, worldSpace=True, matrix=value)
    cmds.setKeyframe(character_joint_plugs(character), time=time)


def _another_scene_character_has_valid_clip(excluded: str) -> bool:
    excluded_identity = character_definition_key(excluded)
    for character in cmds.ls(type=clip_manager.CHARACTER_NODE_TYPE, long=True) or []:
        try:
            if character_definition_key(character) == excluded_identity:
                continue
            values = _motion_maker_info(character, "valid_clip")
            if values and int(values[0]) > 0:
                return True
        except Exception:
            continue
    return False


def _disabled_paste(label: str, detail: str) -> PastePlan:
    return PastePlan(False, label, detail)


def _motion_maker_info(node: str, query: str):
    """Run one pure native info query without creating Maya blank undo items."""

    with undo_safety.suspend_recording():
        return cmds.motionMaker(node, info=query) or []


def _inside(value: float, start: float, end: float) -> bool:
    return float(start) - TIME_TOLERANCE <= float(value) <= float(end) + TIME_TOLERANCE


def _inclusive_frame_count(start: float, end: float) -> int:
    if float(end) < float(start) - TIME_TOLERANCE:
        return 0
    return int(math.floor(float(end) - float(start) + TIME_TOLERANCE)) + 1


def _key_count(plug: str, start: float | None = None, end: float | None = None) -> int:
    kwargs = {"query": True, "keyframeCount": True}
    if start is not None and end is not None:
        kwargs["time"] = (float(start), float(end))
    return int(cmds.keyframe(plug, **kwargs) or 0)


def _scene_state():
    return (
        float(cmds.currentTime(query=True)),
        float(cmds.playbackOptions(query=True, minTime=True)),
        float(cmds.playbackOptions(query=True, maxTime=True)),
        tuple(cmds.ls(selection=True, long=True) or []),
    )


def _restore_scene_state(state):
    current, minimum, maximum, selection = state
    try:
        cmds.playbackOptions(minTime=minimum, maxTime=maximum)
        cmds.currentTime(current, edit=True)
    except Exception:
        pass
    try:
        existing = [node for node in selection if cmds.objExists(node)]
        cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
    except Exception:
        pass


def _undo_named_chunk(name: str):
    try:
        if str(cmds.undoInfo(query=True, undoName=True)) == name:
            cmds.undo()
    except Exception:
        pass


def _fmt(value: float) -> str:
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:g}"
