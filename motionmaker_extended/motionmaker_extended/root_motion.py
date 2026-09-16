"""Non-destructive Root Motion extraction, editable Guide, and canonical Bake.

The service in this module deliberately lives outside Autodesk's private NMC
object graph. It resolves a persisted Extended Clip, reads the Visualization
connected to that Clip's Generator, and transactionally updates one complete
canonical export skeleton owned by the source Character scene identity.
No MotionMaker authoring node is reparented, constrained, keyed, or otherwise
modified.

``momaVisualization`` remains the generated Path/ground source.  A selected
Action Style with one relevant ``movement/jump`` segment may add a strictly
validated airborne-only vertical excursion supplied by :mod:`jump_root`.
Extraction writes a persistent Maya-native Guide; Bake consumes that evaluated
Guide and never silently re-runs automatic extraction.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
import uuid

import maya.api.OpenMaya as om
import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momacharacter import node_interface as character_interface
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import character_export, clip_manager, export_organization, jump_root, root_guide


VISUALIZATION_SHAPE_TYPE = "momaVisualization"
EXPORT_MARKER_ATTR = "motionMakerExtendedGroundExportRoot"
EXPORT_SCHEMA_ATTR = "motionMakerExtendedGroundExportSchema"
EXPORT_RECORD_ATTR = "motionMakerExtendedClipRecordId"
EXPORT_CHARACTER_UUID_ATTR = "motionMakerExtendedSourceCharacterUuid"
EXPORT_GENERATOR_UUID_ATTR = "motionMakerExtendedSourceGeneratorUuid"
EXPORT_VISUALIZATION_UUID_ATTR = "motionMakerExtendedSourceVisualizationUuid"
EXPORT_START_ATTR = "motionMakerExtendedOutputStart"
EXPORT_END_ATTR = "motionMakerExtendedOutputEnd"
EXPORT_PIVOT_ATTR = "motionMakerExtendedPivotOffset"
EXPORT_NAMESPACE_ATTR = "motionMakerExtendedExportNamespace"
EXPORT_PREPARED_RANGES_ATTR = "motionMakerExtendedPreparedRangesJson"
EXPORT_SCHEMA_VERSION = 3
PREPARATION_FINGERPRINT_SCHEMA = 2
TEMP_EXPORT_NAMESPACE_PREFIX = "MMEExport_TMP_"

PREP_UNPREPARED = "unprepared"
PREP_EXTRACTED = "extracted"
PREP_READY = "ready"
PREP_STALE = "stale"
PREP_INVALID = "invalid"

TRANSLATION_TOLERANCE = 1.0e-3  # Maya linear units (normally centimetres)
ORIENTATION_TOLERANCE_DEGREES = 1.0e-2
ROOT_TRANSLATION_TOLERANCE = 1.0e-4
ROOT_ANGLE_TOLERANCE_DEGREES = 1.0e-3
ROOT_SCALE_TOLERANCE = 1.0e-6
KEY_TIME_TOLERANCE = 1.0e-4
# One-time compatibility for schema-1 exact Guide hashes.  These bounds are
# intentionally much tighter than Bake's production pose tolerances; they only
# admit the one-ULP Maya curve tails seen in saved scenes.
LEGACY_GUIDE_TRANSLATION_TOLERANCE = 1.0e-8
LEGACY_GUIDE_ORIENTATION_TOLERANCE_DEGREES = 1.0e-5
BAKED_CHANNELS = (
    "translateX", "translateY", "translateZ",
    "rotateX", "rotateY", "rotateZ",
    "scaleX", "scaleY", "scaleZ",
)


class RootMotionError(clip_manager.ClipManagerError):
    """A predictable source, bake, ownership, or validation failure."""


@dataclass(frozen=True)
class RootPivot:
    """Reference-pose body-centred ground offset in Visualization local axes."""

    local_x: float
    local_z: float
    gait_centroid_world: tuple[float, float, float]
    root_reference_world: tuple[float, float, float]
    reference_forward_world: tuple[float, float, float]

    @property
    def local_offset(self) -> tuple[float, float, float]:
        return self.local_x, 0.0, self.local_z


@dataclass(frozen=True)
class RootSample:
    time: float
    translate: tuple[float, float, float]
    yaw_degrees: float


@dataclass(frozen=True)
class PoseErrorDetail:
    joint: str
    frame: float
    source_world_position: tuple[float, float, float]
    export_world_position: tuple[float, float, float]
    source_quaternion: tuple[float, float, float, float]
    export_quaternion: tuple[float, float, float, float]
    source_world_matrix: tuple[float, ...]
    export_world_matrix: tuple[float, ...]
    error: float


@dataclass(frozen=True)
class ValidationMetrics:
    sample_count: int
    joint_count: int
    max_pose_translation_error: float
    max_pose_orientation_error_degrees: float
    max_root_xz_error: float
    max_root_y_error: float
    max_root_yaw_error_degrees: float
    max_root_pitch_roll_degrees: float
    max_root_scale_error: float
    translation_detail: PoseErrorDetail | None = None
    orientation_detail: PoseErrorDetail | None = None

    @property
    def passed(self) -> bool:
        return (
            self.max_pose_translation_error <= TRANSLATION_TOLERANCE
            and self.max_pose_orientation_error_degrees
            <= ORIENTATION_TOLERANCE_DEGREES
            and self.max_root_xz_error <= ROOT_TRANSLATION_TOLERANCE
            and self.max_root_y_error <= ROOT_TRANSLATION_TOLERANCE
            and self.max_root_yaw_error_degrees <= ROOT_ANGLE_TOLERANCE_DEGREES
            and self.max_root_pitch_roll_degrees
            <= ROOT_ANGLE_TOLERANCE_DEGREES
            and self.max_root_scale_error <= ROOT_SCALE_TOLERANCE
        )


@dataclass(frozen=True)
class PreparedRootMotion:
    record_id: str
    clip_name: str
    character: str
    generator: str
    visualization: str
    export_root: str
    joint_map: tuple[tuple[str, str], ...]
    start_frame: float
    end_frame: float
    pivot: RootPivot
    validation: ValidationMetrics
    warnings: tuple[str, ...]
    animation_export_set: str = ""
    skeletal_mesh_export_set: str = ""
    production_joint_count: int = 0
    generated_joint_count: int = 0
    rebase_start_root: bool = False
    validation_stages: tuple[tuple[str, ValidationMetrics], ...] = ()
    root_policy: str = "ground"
    jump_candidate_ranges: tuple[tuple[float, float], ...] = ()
    jump_bout: tuple[float, float] | None = None
    jump_peak: float = 0.0
    jump_peak_frame: float | None = None
    jump_vertical_offsets: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class ExtractedRootMotion:
    record_id: str
    clip_name: str
    character: str
    generator: str
    visualization: str
    guide: str
    start_frame: float
    end_frame: float
    pivot: RootPivot
    warnings: tuple[str, ...]
    root_policy: str
    jump_candidate_ranges: tuple[tuple[float, float], ...] = ()
    jump_bout: tuple[float, float] | None = None
    jump_peak: float = 0.0
    jump_peak_frame: float | None = None
    jump_vertical_offsets: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class CanonicalExportRig:
    character: str
    export_root: str
    joint_map: tuple[tuple[str, str], ...]
    pivot: RootPivot
    production_joint_count: int
    created: bool


@dataclass(frozen=True)
class PreparationState:
    state: str
    label: str
    detail: str
    export_root: str = ""


@dataclass(frozen=True)
class TempRigRecoveryReport:
    """Result of conservative marker/namespace based crash recovery."""

    deleted_roots: tuple[str, ...]
    deleted_namespaces: tuple[str, ...]
    skipped_roots: tuple[str, ...]


def extract_root_motion(
    manager: clip_manager.ClipManager,
    record_or_id,
    overwrite_modified=False,
) -> ExtractedRootMotion:
    """Extract an automatic proposal into one persistent editable Clip Guide.

    Strict Jump semantic ambiguity is deliberately recoverable here: Ground
    X/Z/Y/yaw is still valid, so the Guide is created with J(t)=0 and a visible
    warning.  Fundamental Visualization/non-finite/scene failures still abort
    without modifying an existing Guide or canonical bake.
    """

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    manager.validate_record(record, exclude_record_id=record.record_id)
    previous_time = float(cmds.currentTime(query=True))
    previous_selection = cmds.ls(selection=True, long=True) or []
    start = float(record.start_frame)
    end = float(record.end_frame)
    times = sample_times(start, end)
    timing = clip_manager.clip_timing(start, end)
    visualization = visualization_for_generator(resolved.generator)
    warnings = list(
        validate_visualization_coverage(
            resolved.generator, visualization, start, end, times
        )
    )
    discovery = character_export.discover_character_skeleton(resolved.character)
    pivot = calculate_body_centered_pivot(
        resolved.character, list(discovery.generated_joints)
    )
    jump_plan = None
    root_policy = "ground"
    intent_fingerprint = []
    try:
        try:
            jump_plan = jump_root.analyze_scene_if_needed(
                resolved.character,
                resolved.action_style,
                visualization,
                sample_times(timing.reserved_start, timing.reserved_end),
                times,
                timing.fps,
            )
        except jump_root.JumpAutomaticUnavailable as exc:
            root_policy = "ground_fallback"
            warning = (
                "Automatic Jump Root Motion could not be resolved: "
                f"{exc} Ground root motion was extracted instead. "
                "Edit the Root Motion Guide manually if needed."
            )
            warnings.append(warning)
        except jump_root.JumpInfrastructureError as exc:
            raise RootMotionError(str(exc)) from exc

        try:
            intent_fingerprint = [
                list(item)
                for item in jump_root.jump_intent_fingerprint(
                    resolved.action_style,
                    timing.reserved_start,
                    timing.reserved_end,
                )
            ]
        except jump_root.JumpAutomaticUnavailable:
            # The warning above is authoritative; ambiguous intent itself is
            # retained as fallback policy rather than invented metadata.
            intent_fingerprint = []

        matrices = [_world_matrix_at(visualization, time) for time in times]
        samples = root_samples_from_matrices(times, matrices, pivot)
        vertical_offsets = (
            {float(time): float(value) for time, value in jump_plan.vertical_offsets}
            if jump_plan is not None
            else None
        )
        samples = apply_vertical_offsets(samples, vertical_offsets)
        guide_samples = tuple(
            root_guide.GuideSample(sample.time, sample.translate, sample.yaw_degrees)
            for sample in samples
        )
        if jump_plan is not None:
            root_policy = jump_plan.policy_name
            warnings.append(
                "Jump policy jump_airborne v"
                f"{jump_plan.policy_version}: raw candidates "
                f"{jump_plan.raw_candidate_ranges}, valid bout "
                f"{jump_plan.valid_bout.first_clear_frame:g}-"
                f"{jump_plan.valid_bout.first_support_frame:g}, "
                f"J peak {jump_plan.valid_bout.peak_excursion:.6g}."
            )
        metadata = {
            "root_policy": root_policy,
            "jump_policy_version": jump_plan.policy_version if jump_plan else 0,
            "jump_intent": intent_fingerprint,
            "jump_candidate_ranges": (
                [list(value) for value in jump_plan.raw_candidate_ranges]
                if jump_plan
                else []
            ),
            "auto_takeoff": (
                jump_plan.valid_bout.first_clear_frame if jump_plan else None
            ),
            # Auto Peak is argmax J(t), never argmax final world-space Root Y.
            "auto_peak": jump_plan.valid_bout.peak_frame if jump_plan else None,
            "auto_landing": (
                jump_plan.valid_bout.first_support_frame if jump_plan else None
            ),
            "jump_peak": jump_plan.valid_bout.peak_excursion if jump_plan else 0.0,
            "jump_vertical_offsets": (
                [list(value) for value in jump_plan.vertical_offsets]
                if jump_plan
                else []
            ),
            "source_revision": _source_revision_for_record(manager, record),
            "warnings": list(warnings),
        }
        asset = root_guide.create_or_update(
            record,
            resolved,
            visualization,
            guide_samples,
            metadata,
            overwrite_modified=overwrite_modified,
        )
    finally:
        try:
            cmds.currentTime(previous_time, edit=True)
            existing = [node for node in previous_selection if cmds.objExists(node)]
            cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
        except Exception:
            pass

    return ExtractedRootMotion(
        record_id=record.record_id,
        clip_name=record.name,
        character=resolved.character,
        generator=resolved.generator,
        visualization=visualization,
        guide=asset.node,
        start_frame=start,
        end_frame=end,
        pivot=pivot,
        warnings=tuple(warnings),
        root_policy=root_policy,
        jump_candidate_ranges=(jump_plan.raw_candidate_ranges if jump_plan else ()),
        jump_bout=(
            (
                jump_plan.valid_bout.first_clear_frame,
                jump_plan.valid_bout.first_support_frame,
            )
            if jump_plan
            else None
        ),
        jump_peak=(jump_plan.valid_bout.peak_excursion if jump_plan else 0.0),
        jump_peak_frame=(jump_plan.valid_bout.peak_frame if jump_plan else None),
        jump_vertical_offsets=(jump_plan.vertical_offsets if jump_plan else ()),
    )


def prepare_clip(manager: clip_manager.ClipManager, record_or_id) -> PreparedRootMotion:
    """Compatibility one-shot route: explicit Extract followed by Guide Bake."""

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    extract_root_motion(manager, record, overwrite_modified=False)
    return bake_root_motion(manager, record)


def bake_root_motion(manager: clip_manager.ClipManager, record_or_id) -> PreparedRootMotion:
    """Bake one existing Guide into its Character's canonical export skeleton.

    A complete shadow hierarchy receives only the selected record range and is
    hard-validated. Once a canonical rig exists, that range and its metadata are
    committed in place. Joint identities stay stable so the independent
    reference-mesh skinClusters are never rebuilt or disconnected by Clip
    preparation.
    """

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    manager.validate_record(record, exclude_record_id=record.record_id)
    previous_time = float(cmds.currentTime(query=True))
    previous_selection = cmds.ls(selection=True, long=True) or []
    start = float(record.start_frame)
    end = float(record.end_frame)
    times = sample_times(start, end)
    timing = clip_manager.clip_timing(start, end)
    rebase_start_root = manager.rebase_start_root(record)
    guide_state = root_guide.state(manager, record)
    if guide_state.state != root_guide.GUIDE_STATE_CURRENT:
        raise RootMotionError(
            guide_state.detail
            or "Root Motion Guide is not current. Extract Root Motion before Bake."
        )
    guide = root_guide.guide_for_record(record, required=True)
    guide_metadata = root_guide.metadata_for_record(guide, record)
    guide_signature = root_guide.curve_signature(guide, start, end)
    guide_root_samples = _root_samples_from_guide(guide, times)
    visualization = visualization_for_generator(resolved.generator)
    warnings = list(guide_metadata.get("warnings", []) or [])
    discovery = character_export.discover_character_skeleton(resolved.character)
    source_joints = list(discovery.production_joints)
    pivot = calculate_body_centered_pivot(
        resolved.character, list(discovery.generated_joints)
    )
    rebase_inverse = (
        _root_sample_matrix(guide_root_samples[0]).inverse()
        if rebase_start_root
        else None
    )
    previous_canonical = find_character_export_roots(resolved.character)
    if len(previous_canonical) > 1:
        raise RootMotionError(
            "Character has multiple committed canonical export roots: "
            + ", ".join(previous_canonical)
        )
    previous_root = previous_canonical[0] if previous_canonical else ""
    if previous_root:
        previous_root = _migrate_canonical_root_name(previous_root, resolved.character)
    previous_entries = _prepared_entries(previous_root) if previous_root else []

    # A repeated Bake of a still-Ready Clip used to rebuild a complete 57-node
    # shadow and rewrite the same canonical keys. In a batch, Maya retained all
    # of that identical curve data for Undo. Metadata alone is not enough to
    # skip work: first prove that the live canonical hierarchy still matches
    # the current source pose/root at every keyed frame and that its export-set
    # membership is intact. A manually edited source/canonical curve therefore
    # falls through to the ordinary transactional rebuild.
    if previous_root and preparation_state(manager, record).state == PREP_READY:
        current_joint_map: dict[str, str] = {}
        current_metrics = None
        animation_export_set = ""
        try:
            current_joint_map = _canonical_joint_map(previous_root, discovery)
            _validate_hierarchy_sanity(previous_root, current_joint_map)
            _validate_complete_skeleton(discovery, current_joint_map, previous_root)
            if not all(
                bool(cmds.getAttr(node + ".visibility"))
                for node in [previous_root, *current_joint_map.values()]
            ):
                raise RootMotionError("Canonical export joint visibility is stale.")
            current_metrics = validate_prepared_hierarchy(
                previous_root,
                current_joint_map,
                visualization,
                pivot,
                times,
                world_rebase_inverse=rebase_inverse,
                root_samples_override=guide_root_samples,
            )
            animation_export_set = character_export.find_export_set(
                resolved.character, character_export.ANIMATION_SET_ROLE
            )
            if not _animation_export_set_is_current(
                animation_export_set, previous_root, current_joint_map
            ):
                animation_export_set = ""
        except Exception:
            # A Ready fingerprint with damaged/missing live scene data is not a
            # no-op. The authoritative Bake below repairs it or reports its
            # normal hard validation error.
            current_metrics = None
        finally:
            try:
                cmds.currentTime(previous_time, edit=True)
                existing = [node for node in previous_selection if cmds.objExists(node)]
                cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
            except Exception:
                pass
        if current_metrics is not None and current_metrics.passed and animation_export_set:
            return _prepared_result(
                record=record,
                resolved=resolved,
                visualization=visualization,
                export_root=_long_name(previous_root),
                joint_map=current_joint_map,
                source_joints=source_joints,
                discovery=discovery,
                start=start,
                end=end,
                pivot=pivot,
                metrics=current_metrics,
                warnings=warnings,
                animation_export_set=animation_export_set,
                rebase_start_root=rebase_start_root,
                validation_stages=(("existing_current", current_metrics),),
                guide_metadata=guide_metadata,
            )
    source_parents = {
        node: tuple(cmds.listRelatives(node, parent=True, fullPath=True) or [])
        for node in source_joints
    }
    new_root = ""
    joint_map: dict[str, str] = {}
    validation_stages: list[tuple[str, ValidationMetrics]] = []
    chunk_open = True
    commit_started = False
    transient_shadow = bool(previous_root)
    shadow_undo_suspended = False

    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Prepare Root Motion")
    try:
        # Once a stable canonical rig exists, the rebuilt hierarchy is only a
        # validation workspace. Recording its 57-node, per-frame animation and
        # later deletion makes Maya retain the complete shadow in Undo for each
        # Clip. Keep that disposable construction out of Undo; the range-local
        # canonical commit below remains fully recorded and reversible.
        if transient_shadow and cmds.undoInfo(
            query=True, stateWithoutFlush=True
        ):
            cmds.undoInfo(stateWithoutFlush=False)
            shadow_undo_suspended = True
        new_root = _create_export_root(record, resolved, visualization, pivot)
        joint_map = _create_export_skeleton(new_root, source_joints)
        _set_export_reference_pose(new_root, joint_map, pivot)
        ensure_export_joint_visibility(new_root)
        solve_metrics, keyed_metrics = _bake_export_hierarchy(
            new_root,
            joint_map,
            visualization,
            pivot,
            times,
            generated_joints=set(discovery.generated_joints),
            world_rebase_inverse=rebase_inverse,
            root_samples_override=guide_root_samples,
        )
        validation_stages.extend(
            (("joint_solve", solve_metrics), ("after_keying", keyed_metrics))
        )
        pre_filter_metrics = validate_prepared_hierarchy(
            new_root,
            joint_map,
            visualization,
            pivot,
            times,
            world_rebase_inverse=rebase_inverse,
            root_samples_override=guide_root_samples,
        )
        validation_stages.append(("before_euler_filter", pre_filter_metrics))
        _filter_export_euler_curves(new_root, joint_map)
        metrics = validate_prepared_hierarchy(
            new_root,
            joint_map,
            visualization,
            pivot,
            times,
            world_rebase_inverse=rebase_inverse,
            root_samples_override=guide_root_samples,
        )
        validation_stages.append(("after_euler_filter", metrics))
        if not metrics.passed:
            raise RootMotionError(
                _validation_failure_message(metrics)
                + " Stage comparison: "
                + _validation_stage_summary(validation_stages)
            )
        _validate_authoring_untouched(source_parents)
        _validate_hierarchy_sanity(new_root, joint_map)
        _validate_complete_skeleton(discovery, joint_map, new_root)

        entries = [
            entry for entry in previous_entries if entry.get("record_id") != record.record_id
        ]
        previous_entry = next(
            (
                entry
                for entry in previous_entries
                if entry.get("record_id") == record.record_id
            ),
            {},
        )
        clear_ranges = {(start, end)}
        if previous_entry:
            try:
                clear_ranges.add(
                    (float(previous_entry["start"]), float(previous_entry["end"]))
                )
            except (KeyError, TypeError, ValueError):
                pass
        source_revision = int(guide_metadata.get("source_revision", 0) or 0)
        entries.append(
            {
                "record_id": record.record_id,
                "name": record.name,
                "generator_uuid": clip_manager.node_uuid(resolved.generator),
                "action_style_uuid": clip_manager.node_uuid(resolved.action_style),
                "visualization_uuid": clip_manager.node_uuid(visualization),
                "start": start,
                "end": end,
                "fingerprint_schema": PREPARATION_FINGERPRINT_SCHEMA,
                "source_revision": source_revision,
                "prepared_source_revision": source_revision,
                "stale": False,
                "rebase_start_root": rebase_start_root,
                "root_policy": str(guide_metadata.get("root_policy", "ground")),
                "jump_policy_version": int(
                    guide_metadata.get("jump_policy_version", 0) or 0
                ),
                "jump_intent": list(guide_metadata.get("jump_intent", []) or []),
                "jump_bout": [
                    value
                    for value in (
                        guide_metadata.get("auto_takeoff"),
                        guide_metadata.get("auto_landing"),
                    )
                    if value is not None
                ],
                "guide_uuid": clip_manager.node_uuid(guide),
                "guide_schema": root_guide.GUIDE_SCHEMA_VERSION,
                "guide_signature_schema": root_guide.CURVE_SIGNATURE_SCHEMA,
                "guide_signature": guide_signature,
            }
        )
        _set_prepared_entries(new_root, entries)
        if shadow_undo_suspended:
            cmds.undoInfo(stateWithoutFlush=True)
            shadow_undo_suspended = False

        # Transactional replacement: the last known-good canonical hierarchy
        # survives every source/bake/validation failure above.
        commit_started = True
        if previous_root:
            stable_joint_map = _commit_animation_to_existing(
                new_root,
                previous_root,
                joint_map,
                discovery,
                sorted(clear_ranges),
                start,
                end,
            )
            _set_export_reference_bind_pose(previous_root, stable_joint_map, pivot)
            committed_metrics = validate_prepared_hierarchy(
                previous_root,
                stable_joint_map,
                visualization,
                pivot,
                times,
                world_rebase_inverse=rebase_inverse,
                root_samples_override=guide_root_samples,
            )
            validation_stages.append(("committed_final", committed_metrics))
            if not committed_metrics.passed:
                raise RootMotionError(
                    "In-place canonical animation commit failed numerical validation: "
                    + _validation_failure_message(committed_metrics)
                )
            metrics = committed_metrics
            _delete_transient_export_root(new_root)
            new_root = _long_name(previous_root)
            joint_map = stable_joint_map
        else:
            joint_uuids = {
                source: clip_manager.node_uuid(export)
                for source, export in joint_map.items()
            }
            for old_root in find_character_export_roots(
                resolved.character, include_legacy=True
            ):
                if old_root != new_root and cmds.objExists(old_root):
                    _delete_export_root(old_root)
            new_root = _commit_canonical_root(new_root, resolved.character)
            joint_map = {
                source: _resolve_uuid(export_uuid, "joint")
                for source, export_uuid in joint_uuids.items()
            }
            if any(not node for node in joint_map.values()):
                raise RootMotionError(
                    "Could not resolve copied joints after export-root rename."
                )
        _validate_single_committed_root(resolved.character, new_root)
        ensure_export_joint_visibility(new_root)
        animation_export_set = character_export.ensure_animation_export_set(
            resolved.character, new_root
        )
        export_organization.ensure_export_container(
            resolved.character, canonical_root=new_root
        )
    except Exception:
        if shadow_undo_suspended:
            cmds.undoInfo(stateWithoutFlush=True)
            shadow_undo_suspended = False
        if new_root and cmds.objExists(new_root):
            if transient_shadow:
                _delete_transient_export_root(new_root)
            elif not commit_started:
                _delete_export_root(new_root)
        # Every exception path rolls back the entire build chunk.  This both
        # preserves an earlier committed rig and prevents a failed pre-commit
        # shadow create/delete sequence from becoming an Undo action that could
        # resurrect a TMP hierarchy later.
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
            chunk_open = False
            try:
                if str(cmds.undoInfo(query=True, undoName=True)) == (
                    "MotionMaker Extended Prepare Root Motion"
                ):
                    cmds.undo()
            except Exception:
                pass
        # Namespace creation/removal is not uniformly undoable across Maya
        # builds.  Apply the same conservative marker-owned recovery pass after
        # the Python transaction has unwound.
        try:
            recover_orphan_temp_rigs()
        except Exception:
            pass
        raise
    finally:
        if shadow_undo_suspended:
            cmds.undoInfo(stateWithoutFlush=True)
        try:
            cmds.currentTime(previous_time, edit=True)
        except Exception:
            pass
        try:
            existing = [node for node in previous_selection if cmds.objExists(node)]
            cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
        except Exception:
            pass
        if chunk_open:
            cmds.undoInfo(closeChunk=True)

    return _prepared_result(
        record=record,
        resolved=resolved,
        visualization=visualization,
        export_root=new_root,
        joint_map=joint_map,
        source_joints=source_joints,
        discovery=discovery,
        start=start,
        end=end,
        pivot=pivot,
        metrics=metrics,
        warnings=warnings,
        animation_export_set=animation_export_set,
        rebase_start_root=rebase_start_root,
        validation_stages=tuple(validation_stages),
        guide_metadata=guide_metadata,
    )


def _prepared_result(
    *,
    record,
    resolved,
    visualization: str,
    export_root: str,
    joint_map: dict[str, str],
    source_joints: list[str],
    discovery,
    start: float,
    end: float,
    pivot: RootPivot,
    metrics: ValidationMetrics,
    warnings: list[str],
    animation_export_set: str,
    rebase_start_root: bool,
    validation_stages: tuple[tuple[str, ValidationMetrics], ...],
    guide_metadata: dict,
) -> PreparedRootMotion:
    """Build the public result for both committed and verified no-op Bakes."""

    return PreparedRootMotion(
        record_id=record.record_id,
        clip_name=record.name,
        character=resolved.character,
        generator=resolved.generator,
        visualization=visualization,
        export_root=export_root,
        joint_map=tuple((source, joint_map[source]) for source in source_joints),
        start_frame=start,
        end_frame=end,
        pivot=pivot,
        validation=metrics,
        warnings=tuple(warnings),
        animation_export_set=animation_export_set,
        skeletal_mesh_export_set="",
        production_joint_count=len(discovery.production_joints),
        generated_joint_count=len(discovery.generated_joints),
        rebase_start_root=rebase_start_root,
        validation_stages=validation_stages,
        root_policy=str(guide_metadata.get("root_policy", "ground")),
        jump_candidate_ranges=tuple(
            tuple(value)
            for value in guide_metadata.get("jump_candidate_ranges", []) or []
        ),
        jump_bout=(
            (
                float(guide_metadata["auto_takeoff"]),
                float(guide_metadata["auto_landing"]),
            )
            if guide_metadata.get("auto_takeoff") is not None
            and guide_metadata.get("auto_landing") is not None
            else None
        ),
        jump_peak=float(guide_metadata.get("jump_peak", 0.0) or 0.0),
        jump_peak_frame=(
            float(guide_metadata["auto_peak"])
            if guide_metadata.get("auto_peak") is not None
            else None
        ),
        jump_vertical_offsets=tuple(
            (float(value[0]), float(value[1]))
            for value in guide_metadata.get("jump_vertical_offsets", []) or []
        ),
    )


def prepare_selected_clip(record_id: str) -> PreparedRootMotion:
    """Stateless command entry point suitable for a shelf or future exporter."""

    return prepare_clip(clip_manager.ClipManager(), record_id)


def ensure_character_export_rig(character: str) -> CanonicalExportRig:
    """Return/create one stable complete reference-pose rig for a Character.

    This Character-level route requires neither a Clip nor Visualization.  It
    exists so one-time reference-mesh preparation can bootstrap the same 56-joint
    topology later used by animation Clip preparation.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    discovery = character_export.discover_character_skeleton(character)
    pivot = calculate_body_centered_pivot(
        character, list(discovery.generated_joints)
    )
    roots = find_character_export_roots(character)
    if len(roots) > 1:
        raise RootMotionError(
            "Character has multiple committed canonical export roots: "
            + ", ".join(roots)
        )
    if roots:
        root = _migrate_canonical_root_name(roots[0], character)
        by_key = _export_joint_map_by_relative_key(root)
        mapping = {
            source: by_key.get(_source_relative_key(source, discovery.source_root), "")
            for source in discovery.production_joints
        }
        if any(not node for node in mapping.values()):
            raise RootMotionError("Existing canonical export rig has incomplete topology.")
        _validate_complete_skeleton(discovery, mapping, root)
        _set_export_reference_bind_pose(root, mapping, pivot)
        ensure_export_joint_visibility(root)
        character_export.ensure_animation_export_set(character, root)
        export_organization.ensure_export_container(character, canonical_root=root)
        return CanonicalExportRig(
            character=character,
            export_root=root,
            joint_map=tuple(mapping.items()),
            pivot=pivot,
            production_joint_count=len(mapping),
            created=False,
        )

    new_root = ""
    chunk_open = True
    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Prepare Export Rig")
    try:
        new_root = _create_character_export_root(character, pivot)
        mapping = _create_export_skeleton(
            new_root, list(discovery.production_joints)
        )
        _set_export_reference_pose(new_root, mapping, pivot)
        ensure_export_joint_visibility(new_root)
        _validate_hierarchy_sanity(new_root, mapping)
        _validate_complete_skeleton(discovery, mapping, new_root)
        uuids = {
            source: clip_manager.node_uuid(exported)
            for source, exported in mapping.items()
        }
        new_root = _commit_canonical_root(new_root, character)
        mapping = {
            source: _resolve_uuid(node_uuid, "joint")
            for source, node_uuid in uuids.items()
        }
        if any(not node for node in mapping.values()):
            raise RootMotionError("Could not resolve canonical joints after rig commit.")
        character_export.ensure_animation_export_set(character, new_root)
        export_organization.ensure_export_container(character, canonical_root=new_root)
    except Exception:
        if new_root and cmds.objExists(new_root):
            _delete_export_root(new_root)
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
        cmds.undo()
        raise
    finally:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
    return CanonicalExportRig(
        character=character,
        export_root=new_root,
        joint_map=tuple(mapping.items()),
        pivot=pivot,
        production_joint_count=len(mapping),
        created=True,
    )


def visualization_for_generator(generator: str) -> str:
    """Resolve only the Visualization connected to the requested Generator."""

    generator = clip_manager.require_node(
        generator, clip_manager.GENERATOR_NODE_TYPE, "Generator"
    )
    try:
        node = generator_interface.NodeInterface(generator).getVisualizationNode()
    except Exception as exc:
        raise RootMotionError(f"Could not query Generator Visualization: {exc}")
    if not node or not cmds.objExists(node):
        raise RootMotionError(
            "The Clip Generator has no Visualization. Create one with the stock "
            "Visualization control (or motionMaker(generator, avs=True)), then "
            "regenerate this Clip before preparing Root Motion."
        )
    node = _long_name(node)
    if cmds.nodeType(node) == VISUALIZATION_SHAPE_TYPE:
        parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
        node = _long_name(parents[0]) if parents else ""
    shapes = cmds.listRelatives(node, shapes=True, fullPath=True) or []
    if not node or not any(cmds.nodeType(shape) == VISUALIZATION_SHAPE_TYPE for shape in shapes):
        raise RootMotionError(
            f"Generator visualization connection is not a momaVisualization transform: {node}"
        )
    return node


def validate_visualization_coverage(
    generator: str,
    visualization: str,
    start: float,
    end: float,
    times: list[float] | None = None,
) -> tuple[str, ...]:
    """Reject missing/obviously stale Visualization data for an output range."""

    times = times or sample_times(start, end)
    missing: dict[str, list[float]] = {}
    for channel in ("translateX", "translateY", "translateZ", "rotateY"):
        keys = cmds.keyframe(
            visualization,
            attribute=channel,
            query=True,
            timeChange=True,
        ) or []
        keys = [float(value) for value in keys]
        channel_missing = [
            time
            for time in times
            if not any(abs(key - time) <= KEY_TIME_TOLERANCE for key in keys)
        ]
        if channel_missing:
            missing[channel] = channel_missing
    if missing:
        details = ", ".join(
            f"{channel} missing {len(values)} sampled frame(s)"
            for channel, values in missing.items()
        )
        raise RootMotionError(
            "Visualization does not contain per-frame generated data across the "
            f"Clip output range {start:g}-{end:g}: {details}. Regenerate the Clip "
            "with this Visualization connected."
        )

    for time in times:
        matrix = _world_matrix_at(visualization, time)
        if not all(math.isfinite(value) for value in matrix):
            raise RootMotionError(
                f"Visualization world matrix is not finite at frame {time:g}."
            )

    warnings = []
    try:
        generation_range = cmds.motionMaker(generator, info="generation_range") or []
        if len(generation_range) >= 2:
            generated_start = float(generation_range[0])
            generated_end = float(generation_range[-1])
            if generated_start > start + KEY_TIME_TOLERANCE or generated_end < end - KEY_TIME_TOLERANCE:
                warnings.append(
                    "Generator generation_range does not cover the Clip output: "
                    f"{generated_start:g}-{generated_end:g} vs {start:g}-{end:g}. "
                    "Concrete per-frame Visualization keys cover the Clip, so "
                    "generation_range was treated as diagnostic only."
                )
        else:
            warnings.append(
                "Generator did not report generation_range; per-frame Visualization keys were used."
            )
    except Exception:
        warnings.append(
            "Generator generation_range could not be queried; per-frame Visualization keys were used."
        )
    warnings.append(
        "Path/Action edits made after the last Generate cannot be timestamp-detected; "
        "regenerate before Prepare when source authoring changed."
    )
    return tuple(warnings)


def character_joints(character: str) -> list[str]:
    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    joints = cmds.motionMaker(character, info="joint_nodes") or []
    result = []
    for joint in joints:
        node = _long_name(joint)
        if not node or cmds.nodeType(node) != "joint":
            raise RootMotionError(f"Character joint list contains an invalid node: {joint}")
        result.append(node)
    if not result:
        raise RootMotionError(f"Character has no exported joint definition: {character}")
    return result


def calculate_body_centered_pivot(character: str, source_joints=None) -> RootPivot:
    """Calculate a generic body-centred ground pivot from reference-pose data."""

    source_joints = source_joints or character_joints(character)
    interface = character_interface.NodeInterface(character)
    gait_joints = [_long_name(node) for node in (interface.getGaitingJoints() or [])]
    gait_joints = [node for node in gait_joints if node and cmds.objExists(node)]
    if not gait_joints:
        raise RootMotionError(
            "Character definition has no gaiting_joints; a body-centred pivot cannot be computed."
        )
    gait_positions = [_matrix_translation(_reference_matrix(node)) for node in gait_joints]
    centroid = tuple(
        sum(position[axis] for position in gait_positions) / len(gait_positions)
        for axis in range(3)
    )
    root_position = _matrix_translation(_reference_matrix(source_joints[0]))

    across = [_long_name(node) for node in (interface.getAcrossPairJoints() or [])]
    across = [node for node in across if node and cmds.objExists(node)]
    forward = None
    if len(across) >= 4:
        pair_a = [_matrix_translation(_reference_matrix(node)) for node in across[:2]]
        pair_b = [_matrix_translation(_reference_matrix(node)) for node in across[2:4]]
        midpoint_a = tuple((pair_a[0][axis] + pair_a[1][axis]) * 0.5 for axis in range(3))
        midpoint_b = tuple((pair_b[0][axis] + pair_b[1][axis]) * 0.5 for axis in range(3))
        candidate = (midpoint_a[0] - midpoint_b[0], 0.0, midpoint_a[2] - midpoint_b[2])
        if _length(candidate) > 1.0e-8:
            forward = _normalize(candidate)
    if forward is None:
        candidate = (centroid[0] - root_position[0], 0.0, centroid[2] - root_position[2])
        if _length(candidate) <= 1.0e-8:
            raise RootMotionError(
                "Character reference data cannot establish a horizontal body-forward axis."
            )
        forward = _normalize(candidate)
    up = (0.0, 1.0, 0.0)
    right = _normalize(_cross(up, forward))
    delta = (
        centroid[0] - root_position[0],
        0.0,
        centroid[2] - root_position[2],
    )
    return RootPivot(
        local_x=_dot(delta, right),
        local_z=_dot(delta, forward),
        gait_centroid_world=centroid,
        root_reference_world=root_position,
        reference_forward_world=forward,
    )


def sample_times(start: float, end: float) -> list[float]:
    """Return inclusive Maya-frame samples, preserving fractional endpoints."""

    start = float(start)
    end = float(end)
    if not (math.isfinite(start) and math.isfinite(end)) or start > end:
        raise RootMotionError(f"Invalid output range: {start:g}-{end:g}")
    result = []
    value = start
    while value <= end + KEY_TIME_TOLERANCE:
        result.append(min(value, end))
        value += 1.0
    if not result or abs(result[-1] - end) > KEY_TIME_TOLERANCE:
        result.append(end)
    # Avoid a duplicate endpoint introduced by floating-point min().
    unique = []
    for value in result:
        if not unique or abs(value - unique[-1]) > KEY_TIME_TOLERANCE:
            unique.append(float(value))
    return unique


def unwrap_degrees(values: list[float]) -> list[float]:
    """Unwrap yaw values so ±180 crossings do not create full-turn spikes."""

    if not values:
        return []
    result = [float(values[0])]
    for raw in values[1:]:
        value = float(raw)
        while value - result[-1] > 180.0:
            value -= 360.0
        while value - result[-1] < -180.0:
            value += 360.0
        result.append(value)
    return result


def root_samples_from_matrices(
    times: list[float],
    visualization_matrices: list[list[float]],
    pivot: RootPivot,
) -> list[RootSample]:
    """Convert Visualization world matrices to clean, body-centred root samples."""

    if len(times) != len(visualization_matrices):
        raise RootMotionError("Root sample times and matrices have different lengths.")
    raw_yaws = [_yaw_degrees(matrix) for matrix in visualization_matrices]
    yaws = unwrap_degrees(raw_yaws)
    result = []
    for time, values, yaw in zip(times, visualization_matrices, yaws):
        radians = math.radians(yaw)
        cosine = math.cos(radians)
        sine = math.sin(radians)
        # Keep the pivot in the clean yaw/ground frame even if an upstream Maya
        # transform ever introduces pitch/roll. Preserve axis scale only for
        # correct spatial placement; the export root itself always stays unit.
        scale_x = math.sqrt(sum(float(values[index]) ** 2 for index in (0, 1, 2)))
        scale_z = math.sqrt(sum(float(values[index]) ** 2 for index in (8, 9, 10)))
        local_x = pivot.local_x * scale_x
        local_z = pivot.local_z * scale_z
        point_x = float(values[12]) + local_x * cosine + local_z * sine
        point_z = float(values[14]) - local_x * sine + local_z * cosine
        # Visualization Y is the generated Path/ground height.  Offset is
        # explicitly projected to the ground plane, so retain this Y exactly.
        result.append(
            RootSample(
                time=float(time),
                translate=(point_x, float(values[13]), point_z),
                yaw_degrees=float(yaw),
            )
        )
    return result


def apply_vertical_offsets(
    samples: list[RootSample],
    vertical_offsets: dict[float, float] | None,
) -> list[RootSample]:
    """Add an optional validated Jump ``J(t)`` without changing Ground XZ/yaw."""

    if not vertical_offsets:
        return samples
    result = []
    for sample in samples:
        offset = _offset_for_time(vertical_offsets, sample.time)
        if not math.isfinite(offset):
            raise RootMotionError(
                f"Jump Root Motion offset is not finite at frame {sample.time:g}."
            )
        result.append(
            RootSample(
                time=sample.time,
                translate=(
                    sample.translate[0],
                    sample.translate[1] + offset,
                    sample.translate[2],
                ),
                yaw_degrees=sample.yaw_degrees,
            )
        )
    return result


def _root_samples_from_guide(guide: str, times: list[float]) -> list[RootSample]:
    """Sample the persistent editable Guide as the final unre-based root truth."""

    guide = root_guide.require_guide(guide)
    matrices = [_world_matrix_at(guide, time) for time in times]
    yaws = unwrap_degrees([_yaw_degrees(matrix) for matrix in matrices])
    result = []
    for time, matrix, yaw in zip(times, matrices, yaws):
        values = (*_matrix_translation(matrix), yaw)
        if not all(math.isfinite(float(value)) for value in values):
            raise RootMotionError(
                f"Root Motion Guide contains a non-finite transform at frame {time:g}."
            )
        scale = _matrix_scale(matrix)
        pitch, _yaw, roll = _matrix_rotation_degrees(matrix)
        if (
            max(abs(pitch), abs(roll)) > ROOT_ANGLE_TOLERANCE_DEGREES
            or max(abs(value - 1.0) for value in scale) > ROOT_SCALE_TOLERANCE
        ):
            raise RootMotionError(
                "Root Motion Guide must remain clean: pitch/roll=0 and scale=1. "
                f"Invalid transform at frame {time:g}."
            )
        result.append(
            RootSample(
                time=float(time),
                translate=_matrix_translation(matrix),
                yaw_degrees=float(yaw),
            )
        )
    return result


def _root_sample_matrix(sample: RootSample) -> om.MMatrix:
    """Build the production clean-root matrix using Maya row-vector semantics."""

    transform = om.MTransformationMatrix()
    transform.setRotation(
        om.MEulerRotation(0.0, math.radians(sample.yaw_degrees), 0.0)
    )
    transform.setTranslation(om.MVector(*sample.translate), om.MSpace.kTransform)
    return transform.asMatrix()


def _transform_root_sample(
    sample: RootSample, world_rebase_inverse: om.MMatrix
) -> RootSample:
    matrix = _root_sample_matrix(sample) * world_rebase_inverse
    values = list(matrix)
    return RootSample(
        time=sample.time,
        translate=_matrix_translation(values),
        yaw_degrees=_yaw_degrees(values),
    )


def _clip_start_rebase_inverse(
    visualization: str,
    pivot: RootPivot,
    start: float,
    vertical_offset: float = 0.0,
) -> om.MMatrix:
    """Return inverse(clean root at Clip Start) for rigid all-joint rebasing."""

    sample = root_samples_from_matrices(
        [float(start)], [_world_matrix_at(visualization, float(start))], pivot
    )[0]
    sample = apply_vertical_offsets([sample], {float(start): float(vertical_offset)})[0]
    return _root_sample_matrix(sample).inverse()


def find_prepared_roots(
    record_id: str | None = None,
    include_temporary: bool = False,
) -> list[str]:
    """Compatibility query for legacy per-Clip and 0.12 canonical roots."""

    result = []
    for node in cmds.ls(type="joint", long=True) or []:
        if not cmds.attributeQuery(EXPORT_MARKER_ATTR, node=node, exists=True):
            continue
        try:
            if not cmds.getAttr(f"{node}.{EXPORT_MARKER_ATTR}"):
                continue
            if not include_temporary and _is_temporary_export_root(node):
                continue
            if record_id is not None:
                legacy = (
                    cmds.getAttr(f"{node}.{EXPORT_RECORD_ATTR}")
                    if cmds.attributeQuery(EXPORT_RECORD_ATTR, node=node, exists=True)
                    else ""
                )
                canonical_ids = {
                    entry.get("record_id") for entry in _prepared_entries(node)
                }
                if legacy != str(record_id) and str(record_id) not in canonical_ids:
                    continue
            result.append(node)
        except Exception:
            continue
    return sorted(result)


def recover_orphan_temp_rigs() -> TempRigRecoveryReport:
    """Remove only uncommitted, marker-confirmed shadow builds after a crash.

    A name match is deliberately insufficient.  A recoverable build must carry
    the Extended export-root marker *and* a private random temporary namespace.
    Roots already present in any objectSet are skipped: committed export roots
    are set members, while a shadow build is never added to export sets before
    commit.  This makes recovery safe for user nodes with similar names and for
    the last known-good canonical rig.
    """

    deleted_roots = []
    deleted_namespaces = []
    skipped_roots = []
    candidates = find_prepared_roots(include_temporary=True)
    for root in candidates:
        if not _is_temporary_export_root(root):
            continue
        root_long = _long_name(root)
        namespace = _export_namespace(root_long)
        sets = cmds.listSets(object=root_long) or []
        if sets:
            skipped_roots.append(root_long)
            continue
        deleted_roots.append(root_long)
        _delete_export_root(root_long, delete_private_namespace_contents=True)
        if namespace and not cmds.namespace(exists=namespace):
            deleted_namespaces.append(namespace)
    return TempRigRecoveryReport(
        deleted_roots=tuple(deleted_roots),
        deleted_namespaces=tuple(deleted_namespaces),
        skipped_roots=tuple(skipped_roots),
    )


def find_character_export_roots(
    character_or_uuid: str, include_legacy: bool = False
) -> list[str]:
    """Find roots owned by one source Character UUID, never by name/order."""

    character_uuid = (
        character_export.character_identity(character_or_uuid)
        if cmds.objExists(character_or_uuid)
        else str(character_or_uuid)
    )
    result = []
    for node in find_prepared_roots():
        if not cmds.attributeQuery(EXPORT_CHARACTER_UUID_ATTR, node=node, exists=True):
            continue
        if cmds.getAttr(f"{node}.{EXPORT_CHARACTER_UUID_ATTR}") != character_uuid:
            continue
        schema = (
            int(cmds.getAttr(f"{node}.{EXPORT_SCHEMA_ATTR}"))
            if cmds.attributeQuery(EXPORT_SCHEMA_ATTR, node=node, exists=True)
            else 1
        )
        if include_legacy or schema >= 2:
            result.append(node)
    return sorted(result)


def preparation_state(
    manager: clip_manager.ClipManager,
    record_or_id,
) -> PreparationState:
    """Return Bake state derived from Guide truth and canonical metadata."""

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    historical_roots = find_prepared_roots(record.record_id)
    generator = clip_manager.resolve_uuid(
        record.generator_uuid, clip_manager.GENERATOR_NODE_TYPE
    )
    if not generator:
        return PreparationState(
            PREP_STALE if historical_roots else PREP_INVALID,
            "Stale" if historical_roots else "Invalid",
            "Prepared source Generator is missing." if historical_roots else "Generator is missing.",
            historical_roots[0] if len(historical_roots) == 1 else "",
        )
    try:
        character = clip_manager.character_for_generator(generator)
        roots = find_character_export_roots(character)
    except Exception as exc:
        return PreparationState(PREP_INVALID, "Invalid", str(exc))
    if len(roots) > 1:
        return PreparationState(
            PREP_INVALID,
            "Invalid",
            "Multiple canonical export roots exist for the Clip Character.",
        )
    root = roots[0] if roots else ""
    entry = next(
        (
            item
            for item in _prepared_entries(root)
            if item.get("record_id") == record.record_id
        ),
        None,
    )
    guide_state = root_guide.state(manager, record)
    if guide_state.state == root_guide.GUIDE_STATE_INVALID:
        return PreparationState(PREP_INVALID, "Invalid", guide_state.detail, root)
    if guide_state.state == root_guide.GUIDE_STATE_STALE:
        return PreparationState(PREP_STALE, "Stale", guide_state.detail, root)
    if guide_state.state == root_guide.GUIDE_STATE_MISSING:
        if entry is not None or historical_roots:
            return PreparationState(
                PREP_STALE,
                "Stale",
                "Legacy canonical data has no editable Root Motion Guide; Extract Root Motion.",
                root or (historical_roots[0] if len(historical_roots) == 1 else ""),
            )
        return PreparationState(
            PREP_UNPREPARED,
            "—",
            "Root Motion has not been extracted.",
            root,
        )
    guide = guide_state.guide
    if entry is None:
        return PreparationState(
            PREP_EXTRACTED,
            "Guide",
            "Root Motion Guide is current but has not been baked.",
            root,
        )
    try:
        resolved = manager.resolve(record)
        visualization = visualization_for_generator(resolved.generator)
        guide_metadata = root_guide.metadata_for_record(guide, record)
        guide_signature = root_guide.curve_signature(
            guide, record.start_frame, record.end_frame
        )
    except Exception as exc:
        return PreparationState(PREP_STALE, "Stale", str(exc), root)
    if int(entry.get("fingerprint_schema", 0) or 0) != PREPARATION_FINGERPRINT_SCHEMA:
        return PreparationState(
            PREP_STALE,
            "Stale",
            "Legacy prepared metadata has no complete 0.12.5 export-policy fingerprint; re-Prepare.",
            root,
        )
    expected = {
        "generator_uuid": clip_manager.node_uuid(resolved.generator),
        "action_style_uuid": clip_manager.node_uuid(resolved.action_style),
        "visualization_uuid": clip_manager.node_uuid(visualization),
    }
    for key, value in expected.items():
        if str(entry.get(key, "")) != value:
            return PreparationState(
                PREP_STALE,
                "Stale",
                f"Prepared source identity changed ({key}).",
                root,
            )
    if str(entry.get("guide_uuid", "")) != clip_manager.node_uuid(guide):
        return PreparationState(
            PREP_STALE,
            "Stale",
            "Baked range references a different Root Motion Guide.",
            root,
        )
    if int(entry.get("guide_schema", 0) or 0) != root_guide.GUIDE_SCHEMA_VERSION:
        return PreparationState(
            PREP_STALE, "Stale", "Baked Guide schema is outdated.", root
        )
    stored_guide_signature = str(entry.get("guide_signature", ""))
    if stored_guide_signature != guide_signature:
        legacy_exact_match = (
            int(entry.get("guide_signature_schema", 1) or 1) < 2
            and stored_guide_signature
            == root_guide.legacy_curve_signature(
                guide, record.start_frame, record.end_frame
            )
        )
        legacy_semantic_match = (
            not legacy_exact_match
            and int(entry.get("guide_signature_schema", 1) or 1) < 2
            and stored_guide_signature
            == str(guide_metadata.get("extracted_signature", ""))
            and _legacy_guide_matches_prepared_root(guide, root, record, entry)
        )
        if not legacy_exact_match and not legacy_semantic_match:
            return PreparationState(
                PREP_STALE,
                "Stale",
                "Root Motion Guide curves changed after Bake.",
                root,
            )
    if str(entry.get("root_policy", "")) != str(
        guide_metadata.get("root_policy", "ground")
    ):
        return PreparationState(
            PREP_STALE, "Stale", "Guide extraction policy differs from Bake.", root
        )
    if bool(entry.get("rebase_start_root", False)) != manager.rebase_start_root(record):
        return PreparationState(
            PREP_STALE,
            "Stale",
            "Rebase Root at Clip Start policy differs from the prepared output.",
            root,
        )
    try:
        prepared_start = float(entry["start"])
        prepared_end = float(entry["end"])
    except (KeyError, TypeError, ValueError):
        prepared_start = prepared_end = float("inf")
    if (
        abs(prepared_start - float(record.start_frame)) > 1.0e-6
        or abs(prepared_end - float(record.end_frame)) > 1.0e-6
    ):
        return PreparationState(
            PREP_STALE,
            "Stale",
            "Clip output Start/End differs from the committed prepared range.",
            root,
        )
    source_revision = int(guide_metadata.get("source_revision", 0) or 0)
    prepared_revision = int(entry.get("prepared_source_revision", 0) or 0)
    if bool(entry.get("stale")) or source_revision != prepared_revision:
        return PreparationState(
            PREP_STALE,
            "Stale",
            str(entry.get("stale_reason", "Generated source changed after Prepare.")),
            root,
        )
    return PreparationState(
        PREP_READY,
        "Ready",
        "Canonical export range matches the current editable Root Motion Guide.",
        root,
    )


def _legacy_guide_matches_prepared_root(guide, root, record, entry) -> bool:
    """Validate old exact hashes against their actual keyed Bake result.

    Schema-1 stored only an irreversible SHA-256 over raw Python floats.  When
    Maya later changes a double by one ULP there is no old semantic payload to
    compare.  The canonical root is the persisted result of that Guide, so a
    strict keyed-frame matrix comparison is the safe compatibility boundary.
    New metadata uses the stable schema-2 signature and never needs this path.
    """

    try:
        start = float(record.start_frame)
        end = float(record.end_frame)
        times = sample_times(start, end)
        for channel in BAKED_CHANNELS:
            keyed = cmds.keyframe(
                root,
                attribute=channel,
                query=True,
                time=(start, end),
                timeChange=True,
            ) or []
            keyed = [float(value) for value in keyed]
            if any(
                not any(abs(key - time) <= KEY_TIME_TOLERANCE for key in keyed)
                for time in times
            ):
                return False
        guide_matrices = [_matrix_attr_at_time(guide, time) for time in times]
        yaws = unwrap_degrees([_yaw_degrees(matrix) for matrix in guide_matrices])
        samples = [
            RootSample(
                time=float(time),
                translate=_matrix_translation(matrix),
                yaw_degrees=float(yaw),
            )
            for time, matrix, yaw in zip(times, guide_matrices, yaws)
        ]
        if bool(entry.get("rebase_start_root", False)):
            inverse = _root_sample_matrix(samples[0]).inverse()
            samples = [_transform_root_sample(sample, inverse) for sample in samples]
        for time, sample in zip(times, samples):
            expected = list(_root_sample_matrix(sample))
            actual = _matrix_attr_at_time(root, time)
            if (
                _translation_distance(expected, actual)
                > LEGACY_GUIDE_TRANSLATION_TOLERANCE
                or _orientation_error_degrees(expected, actual)
                > LEGACY_GUIDE_ORIENTATION_TOLERANCE_DEGREES
            ):
                return False
        return True
    except Exception:
        return False


def _matrix_attr_at_time(node: str, time: float) -> list[float]:
    """Query a world matrix at time without changing Maya's current frame."""

    value = cmds.getAttr(node + ".worldMatrix[0]", time=float(time))
    if not value:
        raise RootMotionError(f"Could not evaluate world matrix: {node}")
    components = value[0] if isinstance(value[0], (list, tuple)) else value
    return [float(component) for component in components]


def mark_clip_stale(
    manager: clip_manager.ClipManager,
    record_or_id,
    reason="Generated through MotionMaker Extended after Prepare.",
) -> bool:
    """Persist an explicit source revision after successful Extended Generate."""

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    guide_changed = root_guide.mark_stale(record, reason)
    roots = find_character_export_roots(resolved.character)
    if len(roots) != 1:
        return guide_changed
    root = roots[0]
    entries = _prepared_entries(root)
    changed = False
    for entry in entries:
        if entry.get("record_id") != record.record_id:
            continue
        entry["source_revision"] = int(entry.get("source_revision", 0) or 0) + 1
        entry["stale"] = True
        entry["stale_reason"] = str(reason)
        changed = True
        break
    if changed:
        _set_prepared_entries(root, entries)
    return changed or guide_changed


def mark_bake_stale(
    manager: clip_manager.ClipManager,
    record_or_id,
    reason="Root Motion Guide was edited after Bake.",
) -> bool:
    """Invalidate only one canonical baked range, never its authored Guide."""

    record = manager.get(record_or_id) if isinstance(record_or_id, str) else record_or_id
    resolved = manager.resolve(record)
    roots = find_character_export_roots(resolved.character)
    if len(roots) != 1:
        return False
    entries = _prepared_entries(roots[0])
    for entry in entries:
        if entry.get("record_id") != record.record_id:
            continue
        entry["stale"] = True
        entry["stale_reason"] = str(reason)
        _set_prepared_entries(roots[0], entries)
        return True
    return False


def _source_revision_for_record(
    manager: clip_manager.ClipManager,
    record,
) -> int:
    """Return the highest persisted explicit source revision for one Clip."""

    revisions = [0]
    guide = root_guide.guide_for_record(record)
    if guide:
        try:
            revisions.append(
                int(
                    root_guide.metadata_for_record(
                        guide, record, required=False
                    ).get("source_revision", 0)
                    or 0
                )
            )
        except Exception:
            pass
    try:
        resolved = manager.resolve(record)
        roots = find_character_export_roots(resolved.character)
        if len(roots) == 1:
            entry = next(
                (
                    item
                    for item in _prepared_entries(roots[0])
                    if item.get("record_id") == record.record_id
                ),
                {},
            )
            revisions.append(int(entry.get("source_revision", 0) or 0))
    except Exception:
        pass
    return max(revisions)


def validate_prepared_hierarchy(
    export_root: str,
    joint_map: dict[str, str],
    visualization: str,
    pivot: RootPivot,
    times: list[float],
    world_rebase_inverse: om.MMatrix | None = None,
    vertical_offsets: dict[float, float] | None = None,
    root_samples_override: list[RootSample] | None = None,
) -> ValidationMetrics:
    """Numerically compare source/export pose and root/Visualization source."""

    max_pose_translation = 0.0
    max_pose_orientation = 0.0
    max_root_xz = 0.0
    max_root_y = 0.0
    max_root_yaw = 0.0
    max_pitch_roll = 0.0
    max_scale = 0.0
    translation_detail = None
    orientation_detail = None

    if root_samples_override is None:
        visualization_matrices = [_world_matrix_at(visualization, time) for time in times]
        desired_roots = root_samples_from_matrices(times, visualization_matrices, pivot)
        desired_roots = apply_vertical_offsets(desired_roots, vertical_offsets)
    else:
        desired_roots = list(root_samples_override)
        if len(desired_roots) != len(times):
            raise RootMotionError("Guide root sample count differs from Bake range.")
    if world_rebase_inverse is not None:
        desired_roots = [
            _transform_root_sample(sample, world_rebase_inverse)
            for sample in desired_roots
        ]
    for time, desired in zip(times, desired_roots):
        cmds.currentTime(time, edit=True)
        for source, export in joint_map.items():
            source_matrix = cmds.xform(source, query=True, worldSpace=True, matrix=True)
            if world_rebase_inverse is not None:
                source_matrix = list(om.MMatrix(source_matrix) * world_rebase_inverse)
            export_matrix = cmds.xform(export, query=True, worldSpace=True, matrix=True)
            translation_error = _translation_distance(source_matrix, export_matrix)
            orientation_error = _orientation_error_degrees(source_matrix, export_matrix)
            if translation_error > max_pose_translation:
                max_pose_translation = translation_error
                translation_detail = _pose_error_detail(
                    source,
                    time,
                    source_matrix,
                    export_matrix,
                    translation_error,
                )
            if orientation_error > max_pose_orientation:
                max_pose_orientation = orientation_error
                orientation_detail = _pose_error_detail(
                    source,
                    time,
                    source_matrix,
                    export_matrix,
                    orientation_error,
                )

        root_matrix = cmds.xform(export_root, query=True, worldSpace=True, matrix=True)
        actual_translation = _matrix_translation(root_matrix)
        max_root_xz = max(
            max_root_xz,
            math.hypot(
                actual_translation[0] - desired.translate[0],
                actual_translation[2] - desired.translate[2],
            ),
        )
        max_root_y = max(max_root_y, abs(actual_translation[1] - desired.translate[1]))
        max_root_yaw = max(
            max_root_yaw,
            abs(_wrapped_angle_delta(_yaw_degrees(root_matrix), desired.yaw_degrees)),
        )
        rotation = cmds.xform(export_root, query=True, worldSpace=True, rotation=True)
        max_pitch_roll = max(max_pitch_roll, abs(rotation[0]), abs(rotation[2]))
        scale = cmds.xform(export_root, query=True, relative=True, scale=True)
        max_scale = max(max_scale, *(abs(float(value) - 1.0) for value in scale))

    metrics = ValidationMetrics(
        sample_count=len(times),
        joint_count=len(joint_map),
        max_pose_translation_error=max_pose_translation,
        max_pose_orientation_error_degrees=max_pose_orientation,
        max_root_xz_error=max_root_xz,
        max_root_y_error=max_root_y,
        max_root_yaw_error_degrees=max_root_yaw,
        max_root_pitch_roll_degrees=max_pitch_roll,
        max_root_scale_error=max_scale,
        translation_detail=translation_detail,
        orientation_detail=orientation_detail,
    )
    if not metrics.passed:
        cmds.warning(
            "MotionMaker Extended canonical validation details: "
            + _pose_detail_summary("translation", metrics.translation_detail)
            + "; "
            + _pose_detail_summary("orientation", metrics.orientation_detail)
        )
    return metrics


def _create_export_root(record, resolved, visualization: str, pivot: RootPivot) -> str:
    return _create_export_root_node(
        character=resolved.character,
        display_name=record.name,
        pivot=pivot,
        record_id=record.record_id,
        generator_uuid=clip_manager.node_uuid(resolved.generator),
        visualization_uuid=clip_manager.node_uuid(visualization),
        start=float(record.start_frame),
        end=float(record.end_frame),
    )


def _create_character_export_root(character: str, pivot: RootPivot) -> str:
    return _create_export_root_node(
        character=character,
        display_name=character.split("|")[-1].split(":")[-1],
        pivot=pivot,
    )


def _create_export_root_node(
    character: str,
    display_name: str,
    pivot: RootPivot,
    record_id: str = "",
    generator_uuid: str = "",
    visualization_uuid: str = "",
    start: float = 0.0,
    end: float = 0.0,
) -> str:
    export_namespace = (
        f"MMEExport_TMP_{_identity_token(character_export.character_identity(character))[:8]}_"
        f"{uuid.uuid4().hex[:8]}"
    )
    if not cmds.namespace(exists=export_namespace):
        cmds.namespace(add=export_namespace)
    name = f"MME_{_safe_name(display_name)}_Root_BUILD_{uuid.uuid4().hex[:8]}"
    root = _long_name(cmds.createNode("joint", name=name, skipSelect=True))
    cmds.setAttr(root + ".jointOrient", 0.0, 0.0, 0.0)
    cmds.setAttr(root + ".rotateOrder", 0)
    cmds.setAttr(root + ".segmentScaleCompensate", False)
    _add_bool_attr(root, EXPORT_MARKER_ATTR, True)
    _add_long_attr(root, EXPORT_SCHEMA_ATTR, EXPORT_SCHEMA_VERSION)
    _add_string_attr(root, EXPORT_RECORD_ATTR, record_id)
    _add_string_attr(
        root,
        EXPORT_CHARACTER_UUID_ATTR,
        character_export.character_identity(character),
    )
    _add_string_attr(root, EXPORT_GENERATOR_UUID_ATTR, generator_uuid)
    _add_string_attr(root, EXPORT_VISUALIZATION_UUID_ATTR, visualization_uuid)
    _add_string_attr(root, EXPORT_NAMESPACE_ATTR, export_namespace)
    _add_double_attr(root, EXPORT_START_ATTR, float(start))
    _add_double_attr(root, EXPORT_END_ATTR, float(end))
    _add_string_attr(root, EXPORT_PREPARED_RANGES_ATTR, "[]")
    cmds.addAttr(root, longName=EXPORT_PIVOT_ATTR, attributeType="double3")
    for suffix in "XYZ":
        cmds.addAttr(
            root,
            longName=EXPORT_PIVOT_ATTR + suffix,
            attributeType="double",
            parent=EXPORT_PIVOT_ATTR,
        )
    cmds.setAttr(
        root + "." + EXPORT_PIVOT_ATTR,
        pivot.local_x,
        0.0,
        pivot.local_z,
        type="double3",
    )
    return root


def _create_export_skeleton(export_root: str, source_joints: list[str]) -> dict[str, str]:
    export_namespace = cmds.getAttr(f"{export_root}.{EXPORT_NAMESPACE_ATTR}") or ""
    if not export_namespace or not cmds.namespace(exists=export_namespace):
        raise RootMotionError("Prepared hierarchy has no valid private export namespace.")
    mapping: dict[str, str] = {}
    pending = list(source_joints)
    while pending:
        progressed = False
        for source in list(pending):
            parents = cmds.listRelatives(source, parent=True, fullPath=True) or []
            source_parent = parents[0] if parents else ""
            if source_parent in source_joints and source_parent not in mapping:
                continue
            export_parent = mapping.get(source_parent, export_root)
            # parentOnly duplicate preserves the complete joint definition
            # (including less common joint transform attributes) without
            # copying descendants, constraints or animation inputs.
            duplicated = cmds.duplicate(
                source,
                parentOnly=True,
                returnRootsOnly=True,
                inputConnections=False,
                name=f"{export_namespace}:MMEExportJoint_{uuid.uuid4().hex[:8]}",
            ) or []
            if not duplicated:
                raise RootMotionError(f"Could not duplicate production joint {source}.")
            temporary = cmds.parent(duplicated[0], export_parent, relative=True)[0]
            joint_uuid = clip_manager.node_uuid(temporary)
            source_basename = source.split("|")[-1].split(":")[-1]
            cmds.rename(temporary, f"{export_namespace}:{source_basename}")
            export = _resolve_uuid(joint_uuid, "joint")
            if not export:
                raise RootMotionError(f"Could not create copied joint for {source}.")
            _copy_joint_reference_attributes(source, export)
            mapping[source] = export
            pending.remove(source)
            progressed = True
        if not progressed:
            raise RootMotionError(
                "Character joint list is not a resolvable parent-first hierarchy: "
                + ", ".join(pending)
            )
    return mapping


def ensure_export_joint_visibility(export_root: str) -> int:
    """Force only a verified Extended canonical/shadow hierarchy visible.

    Source ``CharacterSkeleton=Off`` can leave duplicated joint visibility
    false even though no live source connection is copied.  Canonical display
    must be presentation-independent, so all clean-root + production joints are
    normalized after build/migration and before reference-mesh commit.
    """

    export_root = clip_manager.require_node(export_root, "joint", "Export root")
    if not cmds.attributeQuery(EXPORT_MARKER_ATTR, node=export_root, exists=True) or not bool(
        cmds.getAttr(f"{export_root}.{EXPORT_MARKER_ATTR}")
    ):
        raise RootMotionError(
            f"Refusing to change visibility on an unmanaged joint hierarchy: {export_root}"
        )
    joints = [
        export_root,
        *(cmds.listRelatives(
            export_root, allDescendents=True, fullPath=True, type="joint"
        ) or []),
    ]
    for joint in joints:
        plug = joint + ".visibility"
        if bool(cmds.getAttr(plug)):
            continue
        was_locked = bool(cmds.getAttr(plug, lock=True))
        try:
            if was_locked:
                cmds.setAttr(plug, lock=False)
            cmds.setAttr(plug, True)
        finally:
            if was_locked:
                cmds.setAttr(plug, lock=True)
        if not bool(cmds.getAttr(plug)):
            raise RootMotionError(f"Canonical export joint remained hidden: {joint}")
    return len(joints)


def _copy_joint_reference_attributes(source: str, destination: str):
    scalar_attrs = (
        "rotateOrder",
        "segmentScaleCompensate",
        "inheritsTransform",
        "radius",
        "drawStyle",
    )
    vector_attrs = ("jointOrient", "rotateAxis", "preferredAngle")
    for attr in scalar_attrs:
        if cmds.attributeQuery(attr, node=source, exists=True):
            try:
                cmds.setAttr(f"{destination}.{attr}", cmds.getAttr(f"{source}.{attr}"))
            except Exception:
                pass
    for attr in vector_attrs:
        if cmds.attributeQuery(attr, node=source, exists=True):
            try:
                value = cmds.getAttr(f"{source}.{attr}")[0]
                cmds.setAttr(f"{destination}.{attr}", *value)
            except Exception:
                pass


def _set_export_reference_pose(
    export_root: str,
    joint_map: dict[str, str],
    pivot: RootPivot,
):
    """Place the copied hierarchy in a body-centred ground reference frame.

    Joint ``bindPose`` matrices are source-world reference matrices.  A common
    translation places the gait-effector centroid on the clean root origin;
    rotations, scale, jointOrient and topology remain source-compatible.
    """

    cmds.xform(export_root, worldSpace=True, matrix=[
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ])
    anchor_x = float(pivot.gait_centroid_world[0])
    anchor_z = float(pivot.gait_centroid_world[2])
    for source, exported in joint_map.items():
        matrix = _reference_matrix(source)
        matrix[12] -= anchor_x
        matrix[14] -= anchor_z
        cmds.xform(exported, worldSpace=True, matrix=matrix)
    _set_export_reference_bind_pose(export_root, joint_map, pivot)


def _set_export_reference_bind_pose(
    export_root: str,
    joint_map: dict[str, str],
    pivot: RootPivot,
):
    """Persist the same shifted reference frame on every canonical joint.

    Weighted joints also participate in skinCluster bindPre matrices, while the
    remaining semantic/terminal joints do not.  Keeping their joint.bindPose
    values in source space was invisible to Maya deformation tests but left FBX
    importers free to construct two different reference frames.  This changes
    reference metadata only; Ground Root Motion samples and animation curves are
    untouched.
    """

    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    if cmds.attributeQuery("bindPose", node=export_root, exists=True):
        cmds.setAttr(export_root + ".bindPose", *identity, type="matrix")
    anchor_x = float(pivot.gait_centroid_world[0])
    anchor_z = float(pivot.gait_centroid_world[2])
    for source, exported in joint_map.items():
        if not cmds.attributeQuery("bindPose", node=exported, exists=True):
            continue
        matrix = _reference_matrix(source)
        matrix[12] -= anchor_x
        matrix[14] -= anchor_z
        cmds.setAttr(exported + ".bindPose", *matrix, type="matrix")


def _prepared_entries(root: str) -> list[dict]:
    if not root or not cmds.objExists(root):
        return []
    if not cmds.attributeQuery(EXPORT_PREPARED_RANGES_ATTR, node=root, exists=True):
        return []
    try:
        payload = json.loads(cmds.getAttr(f"{root}.{EXPORT_PREPARED_RANGES_ATTR}") or "[]")
    except Exception:
        return []
    return [entry for entry in payload if isinstance(entry, dict)] if isinstance(payload, list) else []


def _set_prepared_entries(root: str, entries: list[dict]):
    if not cmds.attributeQuery(EXPORT_PREPARED_RANGES_ATTR, node=root, exists=True):
        _add_string_attr(root, EXPORT_PREPARED_RANGES_ATTR, "[]")
    cmds.setAttr(
        f"{root}.{EXPORT_PREPARED_RANGES_ATTR}",
        json.dumps(entries, sort_keys=True, separators=(",", ":")),
        type="string",
    )


def _copy_node_key_range(
    source: str,
    destination: str,
    start: float,
    end: float,
):
    for channel in BAKED_CHANNELS:
        count = cmds.copyKey(
            source,
            attribute=channel,
            time=(start, end),
            option="keys",
            clipboard="api",
        )
        if not count:
            raise RootMotionError(
                f"Validated shadow Bake has no {channel} keys in {start:g}-{end:g}: "
                + source
            )
        cmds.pasteKey(
            destination,
            attribute=channel,
            time=(start,),
            option="merge",
            clipboard="api",
        )


def _commit_animation_to_existing(
    shadow_root: str,
    canonical_root: str,
    shadow_joint_map: dict[str, str],
    discovery,
    clear_ranges: list[tuple[float, float]],
    start: float,
    end: float,
) -> dict[str, str]:
    """Commit only one validated Clip range into stable canonical joint nodes."""

    canonical_map = _canonical_joint_map(canonical_root, discovery)

    targets = [(shadow_root, canonical_root)]
    for source, shadow_joint in shadow_joint_map.items():
        targets.append((shadow_joint, canonical_map[source]))
    for shadow, canonical in targets:
        for clear_start, clear_end in clear_ranges:
            cmds.cutKey(
                canonical,
                attribute=list(BAKED_CHANNELS),
                time=(clear_start, clear_end),
                clear=True,
            )
        _copy_node_key_range(shadow, canonical, start, end)
    for attr in (
        EXPORT_RECORD_ATTR,
        EXPORT_GENERATOR_UUID_ATTR,
        EXPORT_VISUALIZATION_UUID_ATTR,
        EXPORT_PREPARED_RANGES_ATTR,
    ):
        if cmds.attributeQuery(attr, node=shadow_root, exists=True):
            value = cmds.getAttr(f"{shadow_root}.{attr}")
            cmds.setAttr(f"{canonical_root}.{attr}", value or "", type="string")
    for attr in (EXPORT_START_ATTR, EXPORT_END_ATTR):
        cmds.setAttr(
            f"{canonical_root}.{attr}", float(cmds.getAttr(f"{shadow_root}.{attr}"))
        )
    pivot = cmds.getAttr(f"{shadow_root}.{EXPORT_PIVOT_ATTR}")[0]
    cmds.setAttr(
        f"{canonical_root}.{EXPORT_PIVOT_ATTR}", *pivot, type="double3"
    )
    return canonical_map


def _canonical_joint_map(canonical_root: str, discovery) -> dict[str, str]:
    """Resolve production joints to the canonical hierarchy by DAG ancestry."""

    canonical_by_key = _export_joint_map_by_relative_key(canonical_root)
    canonical_map = {}
    for source in discovery.production_joints:
        key = _source_relative_key(source, discovery.source_root)
        canonical = canonical_by_key.get(key)
        if not canonical:
            raise RootMotionError(
                f"Canonical rig topology is missing source joint path: {'/'.join(key)}"
            )
        canonical_map[source] = canonical
    if len(canonical_by_key) != len(canonical_map):
        raise RootMotionError("Canonical rig contains unexpected joint topology.")
    return canonical_map


def _animation_export_set_is_current(
    animation_export_set: str,
    export_root: str,
    joint_map: dict[str, str],
) -> bool:
    """Return whether the existing set has exactly the canonical animation rig."""

    if not animation_export_set or not cmds.objExists(animation_export_set):
        return False
    actual = cmds.ls(
        cmds.sets(animation_export_set, query=True) or [], uuid=True
    ) or []
    expected_nodes = [_long_name(export_root), *joint_map.values()]
    expected = cmds.ls(expected_nodes, uuid=True) or []
    return len(actual) == len(expected) and set(actual) == set(expected)


def _remove_prepared_record_keys(
    export_root: str,
    joint_map: dict[str, str],
    entries: list[dict],
    record_id: str,
):
    """Remove the authoritative baked range for one prepared Clip."""

    for entry in entries:
        if entry.get("record_id") != record_id:
            continue
        try:
            start, end = float(entry["start"]), float(entry["end"])
        except Exception:
            continue
        for node in [export_root, *joint_map.values()]:
            cmds.cutKey(
                node,
                attribute=list(BAKED_CHANNELS),
                time=(start, end),
                clear=True,
            )


def prepared_root_for_record(
    manager: clip_manager.ClipManager, record_or_id
) -> str:
    """Return the canonical root with this Clip's persisted prepared entry.

    Query only nodes carrying the prepared-range metadata attribute. This is a
    cheap state lookup; it deliberately avoids walking every scene joint or the
    canonical 56-joint hierarchy for an Extracted-but-unbaked Clip.
    """

    record = (
        manager.get(record_or_id)
        if isinstance(record_or_id, str)
        else record_or_id
    )
    resolved = manager.resolve(record)
    character_identity = character_export.character_identity(resolved.character)
    candidates = cmds.ls(
        "::*." + EXPORT_PREPARED_RANGES_ATTR,
        objectsOnly=True,
        long=True,
    ) or []
    matches = []
    for root in candidates:
        if _is_temporary_export_root(root):
            continue
        if not cmds.attributeQuery(EXPORT_MARKER_ATTR, node=root, exists=True):
            continue
        if not bool(cmds.getAttr(root + "." + EXPORT_MARKER_ATTR)):
            continue
        if not cmds.attributeQuery(EXPORT_CHARACTER_UUID_ATTR, node=root, exists=True):
            continue
        owner = str(cmds.getAttr(root + "." + EXPORT_CHARACTER_UUID_ATTR) or "")
        if owner != character_identity:
            continue
        if any(
            entry.get("record_id") == record.record_id
            for entry in _prepared_entries(root)
        ):
            matches.append(root)
    if len(matches) > 1:
        raise RootMotionError("Multiple canonical prepared owners: " + record.name)
    return matches[0] if matches else ""


def delete_prepared_for_record(
    manager: clip_manager.ClipManager,
    record_or_id,
    export_root: str = "",
) -> bool:
    """Remove one Clip's canonical keys/entry while preserving the shared rig."""

    record = (
        manager.get(record_or_id)
        if isinstance(record_or_id, str)
        else record_or_id
    )
    resolved = manager.resolve(record)
    root = str(export_root or prepared_root_for_record(manager, record))
    if not root:
        return False
    if not cmds.objExists(root):
        raise RootMotionError("Canonical export root is missing: " + root)
    expected_character = character_export.character_identity(resolved.character)
    actual_character = (
        str(cmds.getAttr(root + "." + EXPORT_CHARACTER_UUID_ATTR) or "")
        if cmds.attributeQuery(EXPORT_CHARACTER_UUID_ATTR, node=root, exists=True)
        else ""
    )
    if actual_character != expected_character:
        raise RootMotionError("Canonical export root belongs to another Character.")
    schema = (
        int(cmds.getAttr(root + "." + EXPORT_SCHEMA_ATTR))
        if cmds.attributeQuery(EXPORT_SCHEMA_ATTR, node=root, exists=True)
        else 0
    )
    if schema < 2:
        raise RootMotionError(
            "Legacy canonical rig needs current prepared ownership metadata: " + root
        )
    entries = _prepared_entries(root)
    matches = [entry for entry in entries if entry.get("record_id") == record.record_id]
    if len(matches) > 1:
        raise RootMotionError("Duplicate prepared ranges: " + record.name)
    if not matches:
        return False
    entry = matches[0]
    try:
        stored_range = (float(entry["start"]), float(entry["end"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RootMotionError("Invalid prepared range metadata: " + record.name) from exc
    if stored_range != (float(record.start_frame), float(record.end_frame)):
        raise RootMotionError(
            "Stored canonical range differs from Clip: " + record.name
        )
    for field, value in (
        ("generator_uuid", record.generator_uuid),
        ("action_style_uuid", record.action_style_uuid),
    ):
        if field in entry and str(entry[field]) != str(value):
            raise RootMotionError(
                "Stored canonical source identity differs from Clip: " + record.name
            )

    # The persisted prepared entry is the authoritative per-Clip Bake owner.
    # Enumerate this one canonical hierarchy only when that entry exists; the
    # delete path deliberately does not run the full production-topology or
    # world-pose validators used by Bake/Timeline relocation.
    joint_map = _export_joint_map_by_relative_key(root)
    _remove_prepared_record_keys(root, joint_map, entries, record.record_id)
    remaining = [
        item for item in entries if item.get("record_id") != record.record_id
    ]
    _set_prepared_entries(root, remaining)

    if (
        cmds.attributeQuery(EXPORT_RECORD_ATTR, node=root, exists=True)
        and str(cmds.getAttr(root + "." + EXPORT_RECORD_ATTR) or "")
        == record.record_id
    ):
        summary = max(
            remaining,
            key=lambda item: float(item.get("start", float("-inf"))),
            default={},
        )
        for attr, field in (
            (EXPORT_RECORD_ATTR, "record_id"),
            (EXPORT_GENERATOR_UUID_ATTR, "generator_uuid"),
            (EXPORT_VISUALIZATION_UUID_ATTR, "visualization_uuid"),
        ):
            if cmds.attributeQuery(attr, node=root, exists=True):
                cmds.setAttr(
                    root + "." + attr,
                    str(summary.get(field, "")),
                    type="string",
                )
        for attr, field in (
            (EXPORT_START_ATTR, "start"),
            (EXPORT_END_ATTR, "end"),
        ):
            if cmds.attributeQuery(attr, node=root, exists=True):
                cmds.setAttr(root + "." + attr, float(summary.get(field, 0.0)))
    return True


def _export_joint_map_by_relative_key(export_root: str) -> dict[tuple[str, ...], str]:
    result = {}
    for child in cmds.listRelatives(export_root, children=True, fullPath=True, type="joint") or []:
        stack = [(child, ())]
        while stack:
            node, parent_key = stack.pop()
            key = (*parent_key, _basename(node))
            result[key] = _long_name(node)
            children = cmds.listRelatives(node, children=True, fullPath=True, type="joint") or []
            stack.extend((child_node, key) for child_node in reversed(children))
    return result


def _source_relative_key(source: str, source_root: str) -> tuple[str, ...]:
    names = []
    node = _long_name(source)
    root = _long_name(source_root)
    while node:
        names.append(_basename(node))
        if node == root:
            return tuple(reversed(names))
        parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
        node = _long_name(parents[0]) if parents else ""
    raise RootMotionError(f"Joint is outside the production skeleton root: {source}")


def _basename(node: str) -> str:
    return node.split("|")[-1].split(":")[-1]


def _bake_export_hierarchy(
    export_root: str,
    joint_map: dict[str, str],
    visualization: str,
    pivot: RootPivot,
    times: list[float],
    generated_joints: set[str] | None = None,
    world_rebase_inverse: om.MMatrix | None = None,
    vertical_offsets: dict[float, float] | None = None,
    root_samples_override: list[RootSample] | None = None,
) -> tuple[ValidationMetrics, ValidationMetrics]:
    if root_samples_override is None:
        matrices = [_world_matrix_at(visualization, time) for time in times]
        root_samples = root_samples_from_matrices(times, matrices, pivot)
        root_samples = apply_vertical_offsets(root_samples, vertical_offsets)
    else:
        root_samples = list(root_samples_override)
        if len(root_samples) != len(times):
            raise RootMotionError("Guide root sample count differs from Bake range.")
    if world_rebase_inverse is not None:
        root_samples = [
            _transform_root_sample(sample, world_rebase_inverse)
            for sample in root_samples
        ]
    source_order = list(joint_map)
    generated_joints = set(source_order) if generated_joints is None else set(generated_joints)
    keyed_channels = list(BAKED_CHANNELS)
    solve_accumulator = _new_pose_accumulator()
    keyed_accumulator = _new_pose_accumulator()
    for root_sample in root_samples:
        time = root_sample.time
        cmds.currentTime(time, edit=True)
        source_matrices = {
            source: cmds.xform(source, query=True, worldSpace=True, matrix=True)
            for source in source_order
        }
        if world_rebase_inverse is not None:
            source_matrices = {
                source: list(om.MMatrix(matrix) * world_rebase_inverse)
                for source, matrix in source_matrices.items()
            }
        cmds.setAttr(export_root + ".translate", *root_sample.translate)
        cmds.setAttr(export_root + ".rotate", 0.0, root_sample.yaw_degrees, 0.0)
        cmds.setAttr(export_root + ".scale", 1.0, 1.0, 1.0)
        cmds.setKeyframe(export_root, attribute=keyed_channels, time=time)
        for source in source_order:
            export = joint_map[source]
            source_parents = cmds.listRelatives(source, parent=True, fullPath=True) or []
            if (
                world_rebase_inverse is None
                and source not in generated_joints
                and source_parents
                and source_parents[0] in joint_map
            ):
                # The complete copied topology and immutable joint reference
                # attributes are identical. Copying evaluated local TRS avoids
                # Maya joint-matrix decomposition drift on ungenerated terminal
                # joints (jaw/eyes/paws/tail) while preserving the same world pose.
                for compound in ("translate", "rotate", "scale"):
                    value = cmds.getAttr(f"{source}.{compound}")[0]
                    cmds.setAttr(f"{export}.{compound}", *value)
            else:
                # The source skeleton root changes parent from Character to the
                # extracted export root and therefore must be re-expressed in
                # world space exactly as in the verified 0.11 math.
                cmds.xform(export, worldSpace=True, matrix=source_matrices[source])
            _update_pose_accumulator(
                solve_accumulator,
                source,
                time,
                source_matrices[source],
                cmds.xform(export, query=True, worldSpace=True, matrix=True),
            )
            cmds.setKeyframe(export, attribute=keyed_channels, time=time)
            _update_pose_accumulator(
                keyed_accumulator,
                source,
                time,
                source_matrices[source],
                cmds.xform(export, query=True, worldSpace=True, matrix=True),
            )

    return (
        _pose_accumulator_metrics(solve_accumulator, len(times), len(joint_map)),
        _pose_accumulator_metrics(keyed_accumulator, len(times), len(joint_map)),
    )


def _filter_export_euler_curves(export_root: str, joint_map: dict[str, str]):
    """Apply Maya's Euler filter as an explicit, separately validated stage."""

    # Maya can choose equivalent ±360 Euler solutions while solving child world
    # matrices. Euler filtering should preserve sampled orientations; the caller
    # validates both sides so any drift is attributed to this stage exactly.
    for node in [export_root, *joint_map.values()]:
        curves = []
        for channel in ("rotateX", "rotateY", "rotateZ"):
            curves.extend(
                cmds.listConnections(
                    f"{node}.{channel}",
                    source=True,
                    destination=False,
                    type="animCurve",
                )
                or []
            )
        curves = list(dict.fromkeys(curves))
        if curves:
            try:
                cmds.filterCurve(curves, filter="euler")
            except Exception:
                # Per-frame samples still preserve pose; validation below is
                # authoritative and will reject any meaningful discontinuity.
                pass


def _new_pose_accumulator() -> dict:
    return {
        "translation": 0.0,
        "orientation": 0.0,
        "translation_detail": None,
        "orientation_detail": None,
    }


def _update_pose_accumulator(
    accumulator: dict,
    source: str,
    time: float,
    source_matrix,
    export_matrix,
):
    translation = _translation_distance(source_matrix, export_matrix)
    orientation = _orientation_error_degrees(source_matrix, export_matrix)
    if translation > accumulator["translation"]:
        accumulator["translation"] = translation
        accumulator["translation_detail"] = _pose_error_detail(
            source, time, source_matrix, export_matrix, translation
        )
    if orientation > accumulator["orientation"]:
        accumulator["orientation"] = orientation
        accumulator["orientation_detail"] = _pose_error_detail(
            source, time, source_matrix, export_matrix, orientation
        )


def _pose_accumulator_metrics(
    accumulator: dict,
    sample_count: int,
    joint_count: int,
) -> ValidationMetrics:
    return ValidationMetrics(
        sample_count=sample_count,
        joint_count=joint_count,
        max_pose_translation_error=float(accumulator["translation"]),
        max_pose_orientation_error_degrees=float(accumulator["orientation"]),
        max_root_xz_error=0.0,
        max_root_y_error=0.0,
        max_root_yaw_error_degrees=0.0,
        max_root_pitch_roll_degrees=0.0,
        max_root_scale_error=0.0,
        translation_detail=accumulator["translation_detail"],
        orientation_detail=accumulator["orientation_detail"],
    )


def _validate_authoring_untouched(source_parents: dict[str, tuple[str, ...]]):
    changed = []
    for node, parents in source_parents.items():
        if not cmds.objExists(node):
            changed.append(f"deleted {node}")
            continue
        current = tuple(cmds.listRelatives(node, parent=True, fullPath=True) or [])
        if current != parents:
            changed.append(f"reparented {node}")
    if changed:
        raise RootMotionError(
            "Authoring hierarchy changed during Root Motion preparation: "
            + ", ".join(changed)
        )


def _validate_hierarchy_sanity(export_root: str, joint_map: dict[str, str]):
    parents = cmds.listRelatives(export_root, parent=True, fullPath=True) or []
    if parents:
        raise RootMotionError(f"Prepared export root is not top-level: {export_root}")
    descendants = cmds.listRelatives(export_root, allDescendents=True, fullPath=True) or []
    constraints = []
    for node in [export_root, *descendants]:
        constraints.extend(
            cmds.listConnections(node, source=True, destination=True, type="constraint")
            or []
        )
    if constraints:
        raise RootMotionError(
            "Prepared hierarchy unexpectedly contains constraint connections: "
            + ", ".join(sorted(set(constraints)))
        )
    if len(set(joint_map.values())) != len(joint_map):
        raise RootMotionError("Prepared joint map contains duplicate destination joints.")
    for source, export in joint_map.items():
        if not cmds.objExists(export) or cmds.nodeType(export) != "joint":
            raise RootMotionError(f"Prepared joint is invalid for {source}: {export}")
        for shear in ("shearXY", "shearXZ", "shearYZ"):
            if cmds.attributeQuery(shear, node=export, exists=True):
                if abs(float(cmds.getAttr(f"{export}.{shear}"))) > 1.0e-8:
                    raise RootMotionError(f"Prepared joint has non-zero shear: {export}.{shear}")


def _validate_complete_skeleton(discovery, joint_map: dict[str, str], export_root: str):
    expected = set(discovery.production_joints)
    if set(joint_map) != expected:
        missing = sorted(expected.difference(joint_map))
        extra = sorted(set(joint_map).difference(expected))
        raise RootMotionError(
            f"Canonical skeleton mismatch; missing={missing}, unexpected={extra}"
        )
    for source, exported in joint_map.items():
        source_parents = cmds.listRelatives(source, parent=True, fullPath=True) or []
        expected_parent = joint_map.get(source_parents[0], export_root) if source_parents else export_root
        actual = cmds.listRelatives(exported, parent=True, fullPath=True) or []
        if not actual or clip_manager.node_uuid(actual[0]) != clip_manager.node_uuid(expected_parent):
            raise RootMotionError(f"Canonical skeleton parent topology differs at {source}.")
    missing_influences = set(discovery.skin_influences).difference(joint_map)
    if missing_influences:
        raise RootMotionError(
            "Canonical skeleton omitted SkinCluster influences: "
            + ", ".join(sorted(missing_influences))
        )


def _validate_single_committed_root(character: str, expected_root: str):
    roots = find_character_export_roots(character)
    expected_uuid = clip_manager.node_uuid(expected_root)
    matching = [node for node in roots if clip_manager.node_uuid(node) == expected_uuid]
    if len(roots) != 1 or len(matching) != 1:
        raise RootMotionError(
            f"Expected one committed export root for Character {character}, found {roots}."
        )


def _commit_canonical_root(root: str, character: str) -> str:
    """Rename the validated shadow namespace/root to stable Character identity."""

    root_uuid = clip_manager.node_uuid(root)
    character_uuid = _identity_token(character_export.character_identity(character))
    stable_namespace = f"MMEExport_{character_uuid[:12]}"
    temporary_namespace = cmds.getAttr(f"{root}.{EXPORT_NAMESPACE_ATTR}") or ""
    if cmds.namespace(exists=stable_namespace):
        remaining = cmds.namespaceInfo(
            stable_namespace, listOnlyDependencyNodes=True, recurse=True
        ) or []
        if remaining:
            raise RootMotionError(
                f"Stable export namespace is not empty after canonical replacement: {stable_namespace}"
            )
        cmds.namespace(removeNamespace=stable_namespace)
    if not temporary_namespace or not cmds.namespace(exists=temporary_namespace):
        raise RootMotionError("Validated shadow hierarchy lost its private namespace.")
    cmds.namespace(rename=[temporary_namespace, stable_namespace])
    cmds.setAttr(f"{root}.{EXPORT_NAMESPACE_ATTR}", stable_namespace, type="string")
    desired_name = f"{stable_namespace}:root"
    if cmds.objExists(desired_name):
        raise RootMotionError(
            "Cannot commit canonical export root because an unmanaged node "
            f"already uses the required name: {desired_name}"
        )
    cmds.rename(root, desired_name)
    renamed = _resolve_uuid(root_uuid, "joint")
    if not renamed:
        raise RootMotionError("Prepared export root could not be resolved after rename.")
    return renamed


def _migrate_canonical_root_name(root: str, character: str) -> str:
    """Rename an owned 0.12/0.12.1 root to ``<private namespace>:root``.

    Ownership is verified by marker + Character identity before any mutation.
    Maya rename preserves the joint UUID and all skinCluster/set connections.
    An unmanaged collision in the private namespace is rejected rather than
    claimed or deleted.
    """

    root = clip_manager.require_node(root, "joint", "Canonical export root")
    if not cmds.attributeQuery(EXPORT_MARKER_ATTR, node=root, exists=True) or not cmds.getAttr(
        f"{root}.{EXPORT_MARKER_ATTR}"
    ):
        raise RootMotionError(f"Refusing to migrate an unowned root: {root}")
    expected_character = character_export.character_identity(character)
    actual_character = cmds.getAttr(f"{root}.{EXPORT_CHARACTER_UUID_ATTR}") or ""
    if actual_character != expected_character:
        raise RootMotionError(f"Canonical root ownership mismatch: {root}")
    namespace = cmds.getAttr(f"{root}.{EXPORT_NAMESPACE_ATTR}") or ""
    if not namespace or not cmds.namespace(exists=namespace):
        raise RootMotionError(f"Canonical root has no valid private namespace: {root}")
    desired = f"{namespace}:root"
    current_short = root.split("|")[-1]
    if current_short == desired:
        return _long_name(root)
    if cmds.objExists(desired):
        desired_uuid = clip_manager.node_uuid(desired)
        if desired_uuid != clip_manager.node_uuid(root):
            raise RootMotionError(
                "Cannot migrate canonical root because an unmanaged/private-name "
                f"collision exists: {desired}"
            )
        return _long_name(desired)
    root_uuid = clip_manager.node_uuid(root)
    cmds.rename(root, desired)
    migrated = _resolve_uuid(root_uuid, "joint")
    if not migrated:
        raise RootMotionError("Canonical root could not be resolved after migration.")
    return migrated


def _export_namespace(root: str) -> str:
    if not root or not cmds.objExists(root):
        return ""
    if not cmds.attributeQuery(EXPORT_NAMESPACE_ATTR, node=root, exists=True):
        return ""
    try:
        return str(cmds.getAttr(f"{root}.{EXPORT_NAMESPACE_ATTR}") or "")
    except Exception:
        return ""


def _is_temporary_export_root(root: str) -> bool:
    """Use marker + owned namespace metadata, never a DAG-name guess."""

    if not root or not cmds.objExists(root):
        return False
    if not cmds.attributeQuery(EXPORT_MARKER_ATTR, node=root, exists=True):
        return False
    try:
        if not bool(cmds.getAttr(f"{root}.{EXPORT_MARKER_ATTR}")):
            return False
    except Exception:
        return False
    namespace = _export_namespace(root)
    return bool(namespace.startswith(TEMP_EXPORT_NAMESPACE_PREFIX))


def _delete_export_root(root: str, delete_private_namespace_contents: bool = False):
    """Delete only a marked export hierarchy and its private empty namespace."""

    if not root or not cmds.objExists(root):
        return
    namespace = _export_namespace(root)
    cmds.delete(root)
    if namespace and cmds.namespace(exists=namespace):
        remaining = cmds.namespaceInfo(namespace, listOnlyDependencyNodes=True) or []
        if remaining and delete_private_namespace_contents:
            # This branch is reserved for a marker-confirmed random TMP
            # namespace.  It removes disconnected animCurves or partial child
            # nodes left by a process crash; committed namespaces never enter it.
            cmds.namespace(
                removeNamespace=namespace,
                deleteNamespaceContent=True,
            )
            return
        if not remaining:
            try:
                cmds.namespace(removeNamespace=namespace)
            except Exception:
                pass


def _delete_transient_export_root(root: str):
    """Delete a validated shadow without retaining it in Maya's Undo queue.

    The shadow has never been committed or exposed as the canonical rig. Its
    only product is the separately recorded range-local key/metadata commit.
    This synchronous scope never crosses UI events and preserves the incoming
    queue and recording state via ``stateWithoutFlush``.
    """

    recording = bool(cmds.undoInfo(query=True, stateWithoutFlush=True))
    if recording:
        cmds.undoInfo(stateWithoutFlush=False)
    try:
        _delete_export_root(root)
    finally:
        if recording:
            cmds.undoInfo(stateWithoutFlush=True)


def _reference_matrix(joint: str) -> list[float]:
    if not cmds.attributeQuery("bindPose", node=joint, exists=True):
        raise RootMotionError(f"Joint has no bind/reference matrix: {joint}")
    value = cmds.getAttr(joint + ".bindPose")
    if isinstance(value, (list, tuple)) and len(value) == 1 and isinstance(value[0], (list, tuple)):
        value = value[0]
    if not isinstance(value, (list, tuple)) or len(value) != 16:
        raise RootMotionError(f"Joint bind/reference matrix is invalid: {joint}")
    return [float(item) for item in value]


def _world_matrix_at(node: str, time: float) -> list[float]:
    cmds.currentTime(time, edit=True)
    return [float(value) for value in cmds.xform(node, query=True, worldSpace=True, matrix=True)]


def _matrix_translation(matrix) -> tuple[float, float, float]:
    return float(matrix[12]), float(matrix[13]), float(matrix[14])


def _matrix_scale(matrix) -> tuple[float, float, float]:
    value = om.MTransformationMatrix(om.MMatrix(matrix)).scale(om.MSpace.kTransform)
    return tuple(float(item) for item in value)


def _matrix_rotation_degrees(matrix) -> tuple[float, float, float]:
    value = om.MTransformationMatrix(om.MMatrix(matrix)).rotation(asQuaternion=False)
    return tuple(math.degrees(float(item)) for item in (value.x, value.y, value.z))


def _yaw_degrees(matrix) -> float:
    # Maya's row-major world matrix stores the local +Z axis in indices 8..10.
    forward_x = float(matrix[8])
    forward_z = float(matrix[10])
    if math.hypot(forward_x, forward_z) <= 1.0e-12:
        raise RootMotionError("Visualization world matrix has no usable horizontal forward axis.")
    return math.degrees(math.atan2(forward_x, forward_z))


def _translation_distance(matrix_a, matrix_b) -> float:
    a = _matrix_translation(matrix_a)
    b = _matrix_translation(matrix_b)
    return math.sqrt(sum((a[index] - b[index]) ** 2 for index in range(3)))


def _orientation_error_degrees(matrix_a, matrix_b) -> float:
    quaternion_a = om.MTransformationMatrix(om.MMatrix(matrix_a)).rotation(asQuaternion=True)
    quaternion_b = om.MTransformationMatrix(om.MMatrix(matrix_b)).rotation(asQuaternion=True)
    dot = abs(
        quaternion_a.x * quaternion_b.x
        + quaternion_a.y * quaternion_b.y
        + quaternion_a.z * quaternion_b.z
        + quaternion_a.w * quaternion_b.w
    )
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(2.0 * math.acos(dot))


def _matrix_quaternion(matrix) -> tuple[float, float, float, float]:
    value = om.MTransformationMatrix(om.MMatrix(matrix)).rotation(asQuaternion=True)
    return float(value.x), float(value.y), float(value.z), float(value.w)


def _pose_error_detail(
    joint: str,
    frame: float,
    source_matrix,
    export_matrix,
    error: float,
) -> PoseErrorDetail:
    return PoseErrorDetail(
        joint=_long_name(joint) or str(joint),
        frame=float(frame),
        source_world_position=_matrix_translation(source_matrix),
        export_world_position=_matrix_translation(export_matrix),
        source_quaternion=_matrix_quaternion(source_matrix),
        export_quaternion=_matrix_quaternion(export_matrix),
        source_world_matrix=tuple(float(value) for value in source_matrix),
        export_world_matrix=tuple(float(value) for value in export_matrix),
        error=float(error),
    )


def _pose_detail_summary(label: str, detail: PoseErrorDetail | None) -> str:
    if detail is None:
        return f"{label}=none"
    return (
        f"{label} joint={detail.joint} frame={detail.frame:g} "
        f"error={detail.error:.9g} sourcePos={detail.source_world_position} "
        f"exportPos={detail.export_world_position} sourceQuat={detail.source_quaternion} "
        f"exportQuat={detail.export_quaternion} sourceMatrix={detail.source_world_matrix} "
        f"exportMatrix={detail.export_world_matrix}"
    )


def _wrapped_angle_delta(a: float, b: float) -> float:
    return (float(a) - float(b) + 180.0) % 360.0 - 180.0


def _offset_for_time(values: dict[float, float], time: float) -> float:
    direct = values.get(float(time))
    if direct is not None:
        return float(direct)
    for sample_time, value in values.items():
        if abs(float(sample_time) - float(time)) <= KEY_TIME_TOLERANCE:
            return float(value)
    return 0.0


def _validation_failure_message(metrics: ValidationMetrics) -> str:
    message = (
        "Prepared hierarchy failed numerical validation: "
        f"pose translation={metrics.max_pose_translation_error:.6g} "
        f"(tol {TRANSLATION_TOLERANCE:g}), "
        f"pose orientation={metrics.max_pose_orientation_error_degrees:.6g} deg "
        f"(tol {ORIENTATION_TOLERANCE_DEGREES:g}), "
        f"root XZ={metrics.max_root_xz_error:.6g}, "
        f"root Y={metrics.max_root_y_error:.6g}, "
        f"root yaw={metrics.max_root_yaw_error_degrees:.6g} deg."
    )
    return (
        message
        + " Worst translation: "
        + _pose_detail_summary("translation", metrics.translation_detail)
        + ". Worst orientation: "
        + _pose_detail_summary("orientation", metrics.orientation_detail)
        + "."
    )


def _validation_stage_summary(
    stages: list[tuple[str, ValidationMetrics]] | tuple[tuple[str, ValidationMetrics], ...]
) -> str:
    return "; ".join(
        f"{name}(translation={metrics.max_pose_translation_error:.9g}, "
        f"orientation={metrics.max_pose_orientation_error_degrees:.9g}deg, "
        f"translationAt="
        f"{metrics.translation_detail.joint if metrics.translation_detail else '-'}@"
        f"{metrics.translation_detail.frame if metrics.translation_detail else '-'}, "
        f"orientationAt="
        f"{metrics.orientation_detail.joint if metrics.orientation_detail else '-'}@"
        f"{metrics.orientation_detail.frame if metrics.orientation_detail else '-'})"
        for name, metrics in stages
    )


def _resolve_uuid(value: str, expected_type: str | None = None) -> str:
    return clip_manager.resolve_uuid(value, expected_type)


def _long_name(node: str | None) -> str:
    if not node:
        return ""
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else ""


def _safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(value)).strip("_")
    if not value:
        return "Clip"
    if value[0].isdigit():
        value = "Clip_" + value
    return value[:80]


def _identity_token(value: str) -> str:
    return hashlib.sha1(str(value).encode("utf-8")).hexdigest()


def _add_bool_attr(node: str, name: str, value: bool):
    cmds.addAttr(node, longName=name, attributeType="bool")
    cmds.setAttr(f"{node}.{name}", bool(value))


def _add_long_attr(node: str, name: str, value: int):
    cmds.addAttr(node, longName=name, attributeType="long")
    cmds.setAttr(f"{node}.{name}", int(value))


def _add_double_attr(node: str, name: str, value: float):
    cmds.addAttr(node, longName=name, attributeType="double")
    cmds.setAttr(f"{node}.{name}", float(value))


def _add_string_attr(node: str, name: str, value: str):
    cmds.addAttr(node, longName=name, dataType="string")
    cmds.setAttr(f"{node}.{name}", str(value), type="string")


def _dot(a, b) -> float:
    return sum(float(a[index]) * float(b[index]) for index in range(3))


def _cross(a, b) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(value) -> float:
    return math.sqrt(_dot(value, value))


def _normalize(value) -> tuple[float, float, float]:
    length = _length(value)
    if length <= 1.0e-12:
        raise RootMotionError("Cannot normalize a zero-length reference vector.")
    return tuple(float(component) / length for component in value)
