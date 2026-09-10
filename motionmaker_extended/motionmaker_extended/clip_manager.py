"""Scene-persistent Animation Clip records for MotionMaker Extended.

Records use Maya node UUIDs for Generator and Action Control identity. The
versioned JSON payload lives on one Extended-owned network node and never adds
attributes to Autodesk MotionMaker nodes or private nmc objects.

The legacy 0.4 metadata node and attribute names intentionally remain stable.
Schema 1-3 payloads are read as Clips and upgraded on the next save.
Pre/post-roll values are derived from the current scene FPS, not persisted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import uuid as python_uuid

import maya.api.OpenMaya as om
import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as action_interface
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import motion_trails


SCHEMA_VERSION = 5
LEGACY_SCHEMA_VERSION = 1
CONTEXT_SECONDS = 1.0

# These names shipped in 0.4. Keep them to discover and update existing scenes.
METADATA_NODE_BASENAME = "motionMakerExtendedTakeManager"
MARKER_ATTR = "motionMakerExtendedTakeManager"
SCHEMA_ATTR = "takeSchemaVersion"
DATA_ATTR = "takeRecordsJson"

DEFAULT_CLIP_LENGTH = 100.0
DEFAULT_RESERVED_START_FRAME = 1.0

GENERATOR_NODE_TYPE = "momaGenerator"
CHARACTER_NODE_TYPE = "momaCharacter"
ACTION_CONTROL_NODE_TYPE = "momaActionControl"


class ClipManagerError(RuntimeError):
    """Base class for predictable Clip validation failures."""


class ClipOverlapError(ClipManagerError):
    """Raised when Character-level reserved timeline ranges collide."""

    def __init__(self, conflicts):
        self.conflicts = tuple(conflicts)
        names = ", ".join(record.name for record in self.conflicts)
        super().__init__(f"Reserved timeline range overlaps Clip(s): {names}")


class ClipReferenceError(ClipManagerError):
    """Raised when a Generator is still referenced by Clip records."""

    def __init__(self, records):
        self.records = tuple(records)
        names = ", ".join(record.name for record in self.records)
        super().__init__(f"Generator is used by Clips: {names}")


@dataclass
class ClipRecord:
    record_id: str
    name: str
    generator_uuid: str
    action_style_uuid: str
    start_frame: float
    end_frame: float

    @classmethod
    def from_dict(cls, data):
        return cls(
            record_id=str(data["record_id"]),
            name=str(data["name"]),
            generator_uuid=str(data["generator_uuid"]),
            action_style_uuid=str(data["action_style_uuid"]),
            start_frame=float(data["start_frame"]),
            end_frame=float(data["end_frame"]),
        )


@dataclass(frozen=True)
class ResolvedClip:
    record: ClipRecord
    generator: str
    character: str
    action_style: str
    action_style_index: int


@dataclass(frozen=True)
class GenerationAudit:
    """Observable post-command coverage; not a native success timestamp."""

    start_frame: float
    end_frame: float
    sample_count: int
    visualization: str
    missing_visualization_keys: tuple[str, ...]
    missing_joint_keys: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.missing_visualization_keys and not self.missing_joint_keys


@dataclass(frozen=True)
class ClipTiming:
    """Derived inclusive frame ranges for one Clip at the current scene FPS."""

    fps: float
    context_frames: float
    reserved_start: float
    reserved_end: float
    pre_start: float
    pre_end: float
    output_start: float
    output_end: float
    post_start: float
    post_end: float
    duration_frames: float
    duration_seconds: float


class ClipManager:
    """Own Clip records, persistence, validation, allocation and generation."""

    def __init__(self, auto_load=True):
        self.records: list[ClipRecord] = []
        # Top-level data only. ClipRecord deliberately remains limited to the
        # five authoring fields plus its own record id.
        self.exporter_mappings: dict[str, dict] = {}
        # Persist only exceptions. Legacy records and newly-created Clips are
        # export-selected by default without adding a field to ClipRecord.
        self.export_excluded_ids: set[str] = set()
        # Export-time policy stays outside ClipRecord so the stable authoring
        # schema remains Name/Generator/Action Style/Start/End only.
        self.clip_export_options: dict[str, dict] = {}
        self.metadata_node = ""
        self.loaded_schema = SCHEMA_VERSION
        self.last_generation_audit: GenerationAudit | None = None
        if auto_load:
            self.load()

    def load(self):
        self.metadata_node = _find_metadata_node()
        self.records = []
        self.exporter_mappings = {}
        self.export_excluded_ids = set()
        self.clip_export_options = {}
        self.loaded_schema = SCHEMA_VERSION
        if not self.metadata_node:
            return self.records

        schema = int(cmds.getAttr(f"{self.metadata_node}.{SCHEMA_ATTR}"))
        if schema > SCHEMA_VERSION:
            raise ClipManagerError(
                f"Clip metadata schema {schema} is newer than supported {SCHEMA_VERSION}."
            )
        payload = cmds.getAttr(f"{self.metadata_node}.{DATA_ATTR}") or ""
        self.loaded_schema = schema
        if not payload:
            return self.records
        try:
            data = json.loads(payload)
            payload_schema = int(data.get("schema", schema))
            if payload_schema > SCHEMA_VERSION:
                raise ClipManagerError(
                    f"Clip payload schema {payload_schema} is newer than supported "
                    f"{SCHEMA_VERSION}."
                )
            self.loaded_schema = min(schema, payload_schema)
            self.records = [ClipRecord.from_dict(item) for item in data.get("records", [])]
            mappings = data.get("game_exporter_mappings", {})
            if mappings is None:
                mappings = {}
            if not isinstance(mappings, dict):
                raise TypeError("game_exporter_mappings must be an object")
            self.exporter_mappings = {
                str(record_id): dict(mapping)
                for record_id, mapping in mappings.items()
                if isinstance(mapping, dict)
            }
            excluded = data.get("game_exporter_excluded_record_ids", [])
            if excluded is None:
                excluded = []
            if not isinstance(excluded, list):
                raise TypeError("game_exporter_excluded_record_ids must be an array")
            live_ids = {record.record_id for record in self.records}
            self.export_excluded_ids = {
                str(record_id) for record_id in excluded if str(record_id) in live_ids
            }
            options = data.get("clip_export_options", {})
            if options is None:
                options = {}
            if not isinstance(options, dict):
                raise TypeError("clip_export_options must be an object")
            self.clip_export_options = {
                str(record_id): {
                    "rebase_start_root": bool(value.get("rebase_start_root", False))
                }
                for record_id, value in options.items()
                if str(record_id) in live_ids and isinstance(value, dict)
                and bool(value.get("rebase_start_root", False))
            }
        except ClipManagerError:
            raise
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ClipManagerError(f"Invalid Clip metadata on {self.metadata_node}: {exc}")
        return self.records

    def save(self):
        node = self.metadata_node
        if not node or not cmds.objExists(node):
            node = _create_metadata_node()
            self.metadata_node = node
        payload = json.dumps(
            {
                "schema": SCHEMA_VERSION,
                "context_policy": {
                    "kind": "scene_fps_seconds",
                    "pre_seconds": CONTEXT_SECONDS,
                    "post_seconds": CONTEXT_SECONDS,
                },
                "records": [asdict(record) for record in self.records],
                "game_exporter_mappings": self.exporter_mappings,
                "game_exporter_excluded_record_ids": sorted(
                    self.export_excluded_ids
                ),
                "clip_export_options": self.clip_export_options,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        cmds.setAttr(f"{node}.{SCHEMA_ATTR}", SCHEMA_VERSION)
        cmds.setAttr(f"{node}.{DATA_ATTR}", payload, type="string")
        self.loaded_schema = SCHEMA_VERSION
        return node

    def get(self, record_id: str) -> ClipRecord:
        for record in self.records:
            if record.record_id == record_id:
                return record
        raise ClipManagerError(f"Unknown Clip record: {record_id}")

    def add(
        self,
        name: str,
        generator: str,
        action_style: str,
        start_frame: float,
        end_frame: float,
    ) -> ClipRecord:
        generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
        action_style = require_node(action_style, ACTION_CONTROL_NODE_TYPE, "Action Style")
        record = ClipRecord(
            record_id=str(python_uuid.uuid4()),
            name=_require_name(name),
            generator_uuid=node_uuid(generator),
            action_style_uuid=node_uuid(action_style),
            start_frame=float(start_frame),
            end_frame=float(end_frame),
        )
        self.validate_record(record)
        self.records.append(record)
        self.save()
        return record

    def update(self, record_id: str, **changes) -> ClipRecord:
        record = self.get(record_id)
        candidate = ClipRecord(**asdict(record))
        if "generator" in changes:
            candidate.generator_uuid = node_uuid(
                require_node(changes.pop("generator"), GENERATOR_NODE_TYPE, "Generator")
            )
        if "action_style" in changes:
            candidate.action_style_uuid = node_uuid(
                require_node(
                    changes.pop("action_style"), ACTION_CONTROL_NODE_TYPE, "Action Style"
                )
            )
        allowed = {"name", "start_frame", "end_frame", "generator_uuid", "action_style_uuid"}
        unknown = set(changes) - allowed
        if unknown:
            raise ClipManagerError(f"Unknown Clip fields: {', '.join(sorted(unknown))}")
        for key, value in changes.items():
            if key == "name":
                value = _require_name(value)
            elif key in ("start_frame", "end_frame"):
                value = float(value)
            setattr(candidate, key, value)
        self.validate_record(candidate, exclude_record_id=record_id)
        record.name = candidate.name
        record.generator_uuid = candidate.generator_uuid
        record.action_style_uuid = candidate.action_style_uuid
        record.start_frame = candidate.start_frame
        record.end_frame = candidate.end_frame
        self.save()
        return record

    def delete(self, record_id: str) -> ClipRecord:
        record = self.get(record_id)
        self.records.remove(record)
        self.export_excluded_ids.discard(record.record_id)
        self.clip_export_options.pop(record.record_id, None)
        self.save()
        return record

    def rebase_start_root(self, record_or_id) -> bool:
        record_id = (
            record_or_id.record_id
            if isinstance(record_or_id, ClipRecord)
            else str(record_or_id)
        )
        self.get(record_id)
        return bool(
            self.clip_export_options.get(record_id, {}).get(
                "rebase_start_root", False
            )
        )

    def set_rebase_start_root(self, record_or_id, enabled: bool) -> bool:
        record_id = (
            record_or_id.record_id
            if isinstance(record_or_id, ClipRecord)
            else str(record_or_id)
        )
        self.get(record_id)
        if enabled:
            self.clip_export_options[record_id] = {"rebase_start_root": True}
        else:
            self.clip_export_options.pop(record_id, None)
        self.save()
        return bool(enabled)

    def is_export_selected(self, record_or_id) -> bool:
        record_id = (
            record_or_id.record_id
            if isinstance(record_or_id, ClipRecord)
            else str(record_or_id)
        )
        # Validate IDs supplied by UI/service callers while preserving the
        # simple default-selected representation.
        self.get(record_id)
        return record_id not in self.export_excluded_ids

    def set_export_selected(self, record_or_id, selected: bool) -> bool:
        record_id = (
            record_or_id.record_id
            if isinstance(record_or_id, ClipRecord)
            else str(record_or_id)
        )
        self.get(record_id)
        if selected:
            self.export_excluded_ids.discard(record_id)
        else:
            self.export_excluded_ids.add(record_id)
        self.save()
        return bool(selected)

    def set_all_export_selected(self, selected: bool) -> None:
        if selected:
            self.export_excluded_ids.clear()
        else:
            self.export_excluded_ids = {record.record_id for record in self.records}
        self.save()

    def export_selected_records(self) -> list[ClipRecord]:
        return [
            record for record in self.records if record.record_id not in self.export_excluded_ids
        ]

    def timing(self, record_or_id) -> ClipTiming:
        record = self.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
        return clip_timing(record.start_frame, record.end_frame)

    def validate_record(self, record: ClipRecord, exclude_record_id: str | None = None):
        resolved = self.resolve(record)
        if not path_for_generator(resolved.generator):
            raise ClipManagerError(
                f'Clip "{record.name}" Generator has no connected Path Locator.'
            )
        if record.start_frame > record.end_frame:
            raise ClipManagerError(
                f"Start frame must not exceed end frame: {record.start_frame} > {record.end_frame}"
            )
        conflicts = self.find_overlaps(
            resolved.character,
            record.start_frame,
            record.end_frame,
            exclude_record_id=exclude_record_id,
        )
        if conflicts:
            raise ClipOverlapError(conflicts)
        return resolved

    def resolve(self, record_or_id) -> ResolvedClip:
        record = self.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
        generator = resolve_uuid(record.generator_uuid, GENERATOR_NODE_TYPE)
        if not generator:
            raise ClipManagerError(
                f'Clip "{record.name}" has a missing Generator ({record.generator_uuid}).'
            )
        character = character_for_generator(generator)
        action_style = resolve_uuid(record.action_style_uuid, ACTION_CONTROL_NODE_TYPE)
        if not action_style:
            raise ClipManagerError(
                f'Clip "{record.name}" has a missing Action Style ({record.action_style_uuid}).'
            )
        action_index = action_style_index(generator, action_style)
        if action_index is None:
            raise ClipManagerError(
                f"Action Style {short_name(action_style)} is not connected to "
                f'{short_name(generator)} for Clip "{record.name}".'
            )
        return ResolvedClip(record, generator, character, action_style, action_index)

    def status(self, record: ClipRecord) -> str:
        try:
            resolved = self.resolve(record)
            if not path_for_generator(resolved.generator):
                return "Missing Path Locator"
            if record.start_frame > record.end_frame:
                return "Invalid range"
            conflicts = self.find_overlaps(
                resolved.character,
                record.start_frame,
                record.end_frame,
                exclude_record_id=record.record_id,
            )
            return "Overlap: " + ", ".join(item.name for item in conflicts) if conflicts else "OK"
        except ClipManagerError as exc:
            return str(exc)

    def find_overlaps(
        self,
        character: str,
        start_frame: float,
        end_frame: float,
        exclude_record_id: str | None = None,
    ) -> list[ClipRecord]:
        """Return same-Character records whose inclusive reserved ranges intersect."""

        character = require_node(character, CHARACTER_NODE_TYPE, "Character")
        # Separate reference instances may share asset-node UUIDs. Match the
        # same reference-aware identity used by holistic Guide/canonical owners.
        from .character_export import character_identity
        character_uuid = character_identity(character)
        proposed = clip_timing(start_frame, end_frame)
        conflicts = []
        for other in self.records:
            if other.record_id == exclude_record_id:
                continue
            other_generator = resolve_uuid(other.generator_uuid, GENERATOR_NODE_TYPE)
            if not other_generator:
                continue
            try:
                other_character = character_for_generator(other_generator)
            except ClipManagerError:
                continue
            if character_identity(other_character) != character_uuid:
                continue
            existing = self.timing(other)
            if (
                proposed.reserved_start <= existing.reserved_end
                and proposed.reserved_end >= existing.reserved_start
            ):
                conflicts.append(other)
        return conflicts

    def next_available_range(
        self,
        generator: str,
        length: float = DEFAULT_CLIP_LENGTH,
        earliest: float | None = None,
    ) -> tuple[float, float]:
        """First-fit an output range while packing complete reserved ranges.

        ``earliest`` is the earliest allowed reserved/context frame. The output
        therefore begins one current-scene second after it.
        """

        from .character_export import character_identity
        generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
        character = character_for_generator(generator)
        length = float(length)
        if length <= 0:
            raise ClipManagerError("Clip length must be greater than zero.")
        context = context_frames()
        candidate_reserved_start = float(
            DEFAULT_RESERVED_START_FRAME if earliest is None else earliest
        )
        ranges = []
        for record in self.records:
            other_generator = resolve_uuid(record.generator_uuid, GENERATOR_NODE_TYPE)
            if not other_generator:
                continue
            try:
                same_character = (
                    character_identity(character_for_generator(other_generator)) == character_identity(character)
                )
            except ClipManagerError:
                continue
            if same_character:
                timing = self.timing(record)
                ranges.append((timing.reserved_start, timing.reserved_end))

        for reserved_start, reserved_end in sorted(ranges):
            output_start = candidate_reserved_start + context
            output_end = output_start + length - 1.0
            candidate_reserved_end = output_end + context
            if candidate_reserved_end < reserved_start:
                return output_start, output_end
            if candidate_reserved_start <= reserved_end:
                candidate_reserved_start = reserved_end + 1.0

        output_start = candidate_reserved_start + context
        return output_start, output_start + length - 1.0

    def records_for_generator(self, generator: str) -> list[ClipRecord]:
        generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
        target_uuid = node_uuid(generator)
        return [record for record in self.records if record.generator_uuid == target_uuid]

    def assert_generator_not_referenced(self, generator: str):
        records = self.records_for_generator(generator)
        if records:
            raise ClipReferenceError(records)

    def focus(self, record_or_id, include_context: bool = True):
        """Frame one Clip for Authoring (context) or Export (output only)."""

        record = self.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
        resolved = self.resolve(record)
        timing = self.timing(record)
        frame_start = timing.reserved_start if include_context else record.start_frame
        frame_end = timing.reserved_end if include_context else record.end_frame
        cmds.playbackOptions(minTime=frame_start, maxTime=frame_end)
        cmds.currentTime(record.start_frame, edit=True)
        path = path_for_generator(resolved.generator)
        if path:
            motion_trails.update_path_motion_trails(
                path, frame_start, frame_end
            )
        return frame_start, frame_end

    def generate(self, record_or_id, command=None):
        """Generate output only, with a best-effort native failure transaction.

        Maya's compiled MotionMaker command sometimes reports neural Success and
        then raises while writing animCurves.  For the real command we isolate
        the write in one undo chunk, verify observable per-frame Visualization
        and generated-joint key coverage, and undo the chunk on a detectable
        failure.  A custom test command keeps the historical lightweight route.
        """

        record = self.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
        return self._generate_range(
            record,
            record.start_frame,
            record.end_frame,
            command=command,
            chunk_name="MotionMaker Extended Generate Clip",
        )

    def generate_selection(
        self,
        record_or_id,
        start_frame: float,
        end_frame: float,
        command=None,
    ):
        """Generate an unrestricted explicit Time Slider range.

        The selected Clip still supplies Generator and Action Style identity.
        The user's finite, ordered sf/ef values are otherwise passed through
        exactly; this explicit operation intentionally does not apply Clip
        output/context boundary policy.
        """

        record = self.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
        start = float(start_frame)
        end = float(end_frame)
        if not all(map(math.isfinite, (start, end))):
            raise ClipManagerError("Selected generation range must contain finite frames.")
        if end < start:
            raise ClipManagerError(
                f"Selected generation Start exceeds End: {start:g} > {end:g}."
            )
        return self._generate_range(
            record,
            start,
            end,
            command=command,
            chunk_name="MotionMaker Extended Generate Selection",
        )

    def _generate_range(
        self,
        record: ClipRecord,
        start_frame: float,
        end_frame: float,
        command=None,
        chunk_name="MotionMaker Extended Generate Clip",
    ):
        """Shared exact-range native generation transaction."""

        resolved = self.validate_record(record, exclude_record_id=record.record_id)
        start_frame = float(start_frame)
        end_frame = float(end_frame)
        native_command = command is None
        command = command or cmds.motionMaker
        self.last_generation_audit = None
        previous_time = float(cmds.currentTime(query=True))
        previous_playback = (
            float(cmds.playbackOptions(query=True, minTime=True)),
            float(cmds.playbackOptions(query=True, maxTime=True)),
        )
        previous_selection = cmds.ls(selection=True, long=True) or []
        chunk_open = False
        try:
            if native_command:
                cmds.undoInfo(openChunk=True, chunkName=chunk_name)
                chunk_open = True
            ensure_action_style_covers_range(
                resolved.action_style,
                start_frame,
                end_frame,
            )
            result = command(
                resolved.generator,
                generate=True,
                asi=resolved.action_style_index,
                sf=start_frame,
                ef=end_frame,
            )
            if native_command:
                self.last_generation_audit = audit_generated_output(
                    resolved,
                    start_frame,
                    end_frame,
                )
                if not self.last_generation_audit.passed:
                    missing = [
                        *self.last_generation_audit.missing_visualization_keys[:4],
                        *self.last_generation_audit.missing_joint_keys[:4],
                    ]
                    raise ClipManagerError(
                        "MotionMaker returned without complete observable output key "
                        "coverage; the generation transaction was rolled back. "
                        + "; ".join(missing)
                    )
            return result
        except Exception:
            if native_command:
                if chunk_open:
                    cmds.undoInfo(closeChunk=True)
                    chunk_open = False
                try:
                    if str(cmds.undoInfo(query=True, undoName=True)) == chunk_name:
                        cmds.undo()
                except Exception:
                    pass
            raise
        finally:
            if chunk_open:
                cmds.undoInfo(closeChunk=True)
            try:
                cmds.playbackOptions(
                    minTime=previous_playback[0], maxTime=previous_playback[1]
                )
                cmds.currentTime(previous_time, edit=True)
            except Exception:
                pass
            try:
                existing = [node for node in previous_selection if cmds.objExists(node)]
                cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
            except Exception:
                pass


def scene_fps() -> float:
    """Return frames per second for Maya's current UI time unit."""

    return float(om.MTime(1.0, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()))


def context_frames() -> float:
    """Return the current one-second context expressed in scene frames."""

    return scene_fps() * CONTEXT_SECONDS


def clip_timing(start_frame: float, end_frame: float) -> ClipTiming:
    """Calculate inclusive pre/output/post ranges without persisting derived data."""

    start = float(start_frame)
    end = float(end_frame)
    fps = scene_fps()
    context = fps * CONTEXT_SECONDS
    duration_frames = end - start + 1.0
    return ClipTiming(
        fps=fps,
        context_frames=context,
        reserved_start=start - context,
        reserved_end=end + context,
        pre_start=start - context,
        pre_end=start - 1.0,
        output_start=start,
        output_end=end,
        post_start=end + 1.0,
        post_end=end + context,
        duration_frames=duration_frames,
        duration_seconds=duration_frames / fps if fps else 0.0,
    )


def node_uuid(node: str) -> str:
    node = require_existing_node(node)
    values = cmds.ls(node, uuid=True) or []
    if not values:
        raise ClipManagerError(f"Could not query Maya UUID: {node}")
    return values[0]


def resolve_uuid(value: str, expected_type: str | None = None) -> str:
    if not value:
        return ""
    matches = cmds.ls(value, long=True) or []
    if not matches:
        nodes = cmds.ls(type=expected_type, long=True) if expected_type else cmds.ls(long=True)
        for node in nodes or []:
            if (cmds.ls(node, uuid=True) or [None])[0] == value:
                matches = [node]
                break
    for node in matches:
        if not cmds.objExists(node):
            continue
        if expected_type and cmds.nodeType(node) != expected_type:
            continue
        return (cmds.ls(node, long=True) or [node])[0]
    return ""


def action_style_nodes(generator: str) -> list[tuple[int, str]]:
    generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
    interface = generator_interface.NodeInterface(generator)
    result = []
    for index in interface.getActionStylesIndices() or []:
        node = interface.getActionControlNode(index)
        if node and cmds.objExists(node) and cmds.nodeType(node) == ACTION_CONTROL_NODE_TYPE:
            result.append((int(index), (cmds.ls(node, long=True) or [node])[0]))
    return result


def action_style_index(generator: str, action_style: str) -> int | None:
    action_uuid = node_uuid(action_style)
    for index, node in action_style_nodes(generator):
        if node_uuid(node) == action_uuid:
            return index
    return None


def action_style_display_name(node: str) -> str:
    node = require_node(node, ACTION_CONTROL_NODE_TYPE, "Action Style")
    try:
        return str(action_interface.NodeInterface(node).getActionStyle())
    except Exception:
        return short_name(node)


def action_style_time_ranges(node: str) -> list[tuple[int, float, float]]:
    """Return Action Control Active Windows with stable logical indices."""

    node = require_node(node, ACTION_CONTROL_NODE_TYPE, "Action Style")
    interface = action_interface.NodeInterface(node)
    return [
        (int(index), float(values[0]), float(values[1]))
        for index, values in (interface.getTimeRangeItems() or [])
        if values is not None
    ]


def action_style_covers_range(node: str, start_frame: float, end_frame: float) -> bool:
    """Whether the union of Active Windows covers every inclusive output frame."""

    start = float(start_frame)
    end = float(end_frame)
    if start > end:
        return False
    covered_end = None
    for _index, range_start, range_end in sorted(
        action_style_time_ranges(node), key=lambda item: (item[1], item[2])
    ):
        if range_end < start or range_start > end:
            continue
        clipped_start = max(start, range_start)
        clipped_end = min(end, range_end)
        if covered_end is None:
            if clipped_start > start:
                return False
            covered_end = clipped_end
        elif clipped_start > covered_end + 1.0:
            return False
        else:
            covered_end = max(covered_end, clipped_end)
        if covered_end >= end:
            return True
    return False


def ensure_action_style_covers_range(
    node: str,
    start_frame: float,
    end_frame: float,
) -> tuple[int, float, float] | None:
    """Guarantee one Action Style Active Window union covers a Clip output.

    Existing windows already covering the output are untouched. Otherwise all
    windows connected by overlap/adjacency to the requested Clip are merged into
    one logical element and extended to the Clip boundaries. Unrelated windows
    remain unchanged, and a new element is created when none intersects.
    """

    node = require_node(node, ACTION_CONTROL_NODE_TYPE, "Action Style")
    start = float(start_frame)
    end = float(end_frame)
    if start > end:
        raise ClipManagerError(f"Clip Start exceeds End: {start:g} > {end:g}")
    if action_style_covers_range(node, start, end):
        return None

    interface = action_interface.NodeInterface(node)
    ranges = action_style_time_ranges(node)
    merge_start = start
    merge_end = end
    included = []
    changed = True
    while changed:
        changed = False
        for item in ranges:
            if item in included:
                continue
            index, range_start, range_end = item
            if range_end < merge_start - 1.0 or range_start > merge_end + 1.0:
                continue
            included.append(item)
            merge_start = min(merge_start, range_start)
            merge_end = max(merge_end, range_end)
            changed = True

    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Ensure Action Range")
    try:
        if included:
            target_index = min(item[0] for item in included)
            interface.setTimeRange(merge_start, merge_end, target_index)
            obsolete = [item[0] for item in included if item[0] != target_index]
            if obsolete:
                interface.removeTimeRanges(obsolete)
        else:
            target_index = interface.getNextTimeRangeIndex()
            interface.setTimeRange(start, end, target_index)
            merge_start, merge_end = start, end
    finally:
        cmds.undoInfo(closeChunk=True)

    if not action_style_covers_range(node, start, end):
        raise ClipManagerError(
            f"Could not make Action Style {short_name(node)} cover "
            f"Clip range {start:g}-{end:g}."
        )
    return int(target_index), float(merge_start), float(merge_end)


def generator_nodes() -> list[str]:
    return sorted(cmds.ls(type=GENERATOR_NODE_TYPE, long=True) or [])


def path_for_generator(generator: str) -> str:
    """Resolve the Generator's live pathController connection as a transform."""

    generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
    try:
        path = generator_interface.NodeInterface(generator).getPathControl()
    except Exception:
        return ""
    if not path or not cmds.objExists(path):
        return ""
    path = (cmds.ls(path, long=True) or [path])[0]
    if cmds.nodeType(path) == motion_trails.PATH_SHAPE_NODE_TYPE:
        parents = cmds.listRelatives(path, parent=True, path=True) or []
        path = parents[0] if parents else ""
    if not path:
        return ""
    shapes = cmds.listRelatives(path, shapes=True, path=True) or []
    if not any(cmds.nodeType(shape) == motion_trails.PATH_SHAPE_NODE_TYPE for shape in shapes):
        return ""
    return (cmds.ls(path, long=True) or [path])[0]


def character_for_generator(generator: str) -> str:
    generator = require_node(generator, GENERATOR_NODE_TYPE, "Generator")
    parents = cmds.listRelatives(generator, parent=True, path=True) or []
    if len(parents) != 1 or cmds.nodeType(parents[0]) != CHARACTER_NODE_TYPE:
        raise ClipManagerError(
            f"Generator is not a direct child of a MotionMaker Character: {generator}"
        )
    return (cmds.ls(parents[0], long=True) or parents)[0]


def audit_generated_output(
    resolved: ResolvedClip,
    start_frame: float,
    end_frame: float,
) -> GenerationAudit:
    """Check concrete output keys because ``generation_range`` is not exact.

    Maya 2027 can return a broad Generator range (for example 1-120 after an
    explicit 1-12 call), so it is diagnostic only.  The stable evidence exposed
    by the native plug-in is per-frame output keys on the connected
    Visualization and MotionMaker-generated Character joints.
    """

    samples = _inclusive_sample_times(start_frame, end_frame)
    visualization = _generator_visualization(resolved.generator)
    missing_visualization = []
    if visualization:
        for channel in ("translateX", "translateY", "translateZ", "rotateY"):
            key_times = _key_times(visualization, channel)
            missing = [time for time in samples if not _has_time(key_times, time)]
            if missing:
                missing_visualization.append(
                    f"Visualization.{channel} missing {len(missing)} frame(s)"
                )

    missing_joint = []
    joints = cmds.motionMaker(resolved.character, info="joint_nodes") or []
    for joint in joints:
        for channel in (
            "translateX", "translateY", "translateZ",
            "rotateX", "rotateY", "rotateZ",
        ):
            key_times = _key_times(joint, channel)
            missing = [time for time in samples if not _has_time(key_times, time)]
            if missing:
                missing_joint.append(
                    f"{short_name(joint)}.{channel} missing {len(missing)} frame(s)"
                )
    return GenerationAudit(
        start_frame=float(start_frame),
        end_frame=float(end_frame),
        sample_count=len(samples),
        visualization=visualization,
        missing_visualization_keys=tuple(missing_visualization),
        missing_joint_keys=tuple(missing_joint),
    )


def _generator_visualization(generator: str) -> str:
    try:
        node = generator_interface.NodeInterface(generator).getVisualizationNode()
    except Exception as exc:
        raise ClipManagerError(f"Could not query Generator Visualization: {exc}")
    if not node or not cmds.objExists(node):
        return ""
    node = (cmds.ls(node, long=True) or [node])[0]
    if cmds.nodeType(node) == "momaVisualization":
        parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
        node = parents[0] if parents else ""
    if not node or not cmds.objExists(node):
        raise ClipManagerError("Generator Visualization transform is invalid.")
    return (cmds.ls(node, long=True) or [node])[0]


def _inclusive_sample_times(start_frame: float, end_frame: float) -> list[float]:
    start = float(start_frame)
    end = float(end_frame)
    if end < start:
        return []
    result = []
    value = start
    while value <= end + 1.0e-6:
        result.append(min(value, end))
        value += 1.0
    if not result or abs(result[-1] - end) > 1.0e-6:
        result.append(end)
    return result


def _key_times(node: str, channel: str) -> tuple[float, ...]:
    values = cmds.keyframe(
        node, attribute=channel, query=True, timeChange=True
    ) or []
    return tuple(float(value) for value in values)


def _has_time(values: tuple[float, ...], time: float) -> bool:
    return any(abs(value - float(time)) <= 1.0e-4 for value in values)


def require_node(node: str, node_type: str, label: str) -> str:
    node = require_existing_node(node)
    if cmds.nodeType(node) != node_type:
        raise ClipManagerError(f"Not a MotionMaker {label}: {node}")
    return (cmds.ls(node, long=True) or [node])[0]


def require_existing_node(node: str) -> str:
    matches = cmds.ls(node, long=True) or []
    if not matches or not cmds.objExists(matches[0]):
        raise ClipManagerError(f"Maya node does not exist: {node}")
    return matches[0]


def short_name(node: str) -> str:
    return str(node).split("|")[-1]


def generate_clip(record_id: str, command=None):
    """Stateless command entry point suitable for a future Maya hotkey."""

    return ClipManager().generate(record_id, command=command)


def focus_clip(record_id: str):
    """Stateless full-context playback-range helper for a future Maya hotkey."""

    return ClipManager().focus(record_id)


def _require_name(value) -> str:
    value = str(value).strip()
    if not value:
        raise ClipManagerError("Clip name cannot be empty.")
    return value


def _find_metadata_node() -> str:
    for node in cmds.ls(type="network", long=True) or []:
        if not cmds.attributeQuery(MARKER_ATTR, node=node, exists=True):
            continue
        try:
            if cmds.getAttr(f"{node}.{MARKER_ATTR}"):
                return node
        except Exception:
            continue
    return ""


def _create_metadata_node() -> str:
    # A plain createNode selects the metadata node, which makes Autodesk's
    # selection-driven Editor unload the current Character. Metadata creation
    # must be invisible to the user's Path/Generator authoring selection.
    node = cmds.createNode("network", name=METADATA_NODE_BASENAME, skipSelect=True)
    cmds.addAttr(node, longName=MARKER_ATTR, attributeType="bool", defaultValue=True)
    cmds.addAttr(node, longName=SCHEMA_ATTR, attributeType="long", defaultValue=SCHEMA_VERSION)
    cmds.addAttr(node, longName=DATA_ATTR, dataType="string")
    cmds.setAttr(f"{node}.{MARKER_ATTR}", True)
    cmds.setAttr(f"{node}.{SCHEMA_ATTR}", SCHEMA_VERSION)
    cmds.setAttr(f"{node}.{DATA_ATTR}", "", type="string")
    return node


def next_clip_name(records):
    """Shared default naming for table and timeline authoring."""
    used = {record.name for record in records}
    if 'Clip' not in used:
        return 'Clip'
    index = 2
    while f'Clip {index}' in used:
        index += 1
    return f'Clip {index}'
