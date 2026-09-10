"""Strict jump-tag vertical Root Motion analysis for standard MotionMaker characters.

This module only chooses an optional vertical root target.  It does not bake a
skeleton, mutate Clip records, or own export data.  Ground Clips return
``None`` and retain the proven ``VisualizationY`` contract.  A relevant
``movement/jump`` segment must instead produce exactly one geometrically and
numerically validated airborne traversal bout or preparation fails explicitly.

The generated torso trajectory used here is a *proxy*, not a physical COM.
Paw helper locators are geometric clearance evidence, not native contact data.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import statistics

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as action_interface
from maya.plugin.motionMaker.nodes.momacharacter import node_interface as character_interface

from . import clip_manager


POLICY_NAME = "jump_airborne"
POLICY_VERSION = 1

# Every threshold is scale/time/noise relative.  These constants describe the
# semantic detector; none is a canine-specific centimetre or frame count.
GROUNDED_LOWER_QUANTILE = 0.40
CLEARANCE_BODY_HEIGHT_FRACTION = 0.04
CLEARANCE_NOISE_MAD_MULTIPLIER = 6.0
EXIT_HYSTERESIS_RATIO = 0.60
MIN_AIRBORNE_SECONDS = 0.10
SEARCH_PADDING_SECONDS = 1.0
TRAVERSAL_PEAK_BODY_HEIGHT_FRACTION = 0.05
TRAVERSAL_PEAK_NOISE_MAD_MULTIPLIER = 2.5
NEGATIVE_NOISE_BODY_HEIGHT_FRACTION = 0.005
NEGATIVE_NOISE_MAD_MULTIPLIER = 0.5
POSITIVE_AREA_DOMINANCE_RATIO = 3.0
PROMINENT_PEAK_FRACTION = 0.65


class JumpRootError(RuntimeError):
    """A predictable Jump eligibility, ownership, phase, or arc failure."""


class JumpAutomaticUnavailable(JumpRootError):
    """Automatic J(t) is ambiguous/unsupported but Ground extraction is valid."""


class JumpInfrastructureError(JumpRootError):
    """Sampled source data is fundamentally invalid; Ground fallback is unsafe."""


@dataclass(frozen=True)
class JumpIntentSegment:
    start: float
    end: float | None
    group_index: int
    tag_index: int

    def fingerprint(self) -> tuple[float, float | None, int, int]:
        return self.start, self.end, self.group_index, self.tag_index


@dataclass(frozen=True)
class JumpFrameSample:
    time: float
    ground_y: float
    torso_relative_y: float
    paw_clearances: tuple[float, float, float, float]


@dataclass(frozen=True)
class PawThreshold:
    grounded_baseline: float
    grounded_noise_mad: float
    enter_clearance: float
    exit_clearance: float


@dataclass(frozen=True)
class AirborneCandidate:
    first_clear_frame: float
    last_clear_frame: float
    first_support_frame: float | None
    duration_seconds: float
    peak_frame: float | None
    peak_excursion: float
    minimum_excursion: float
    positive_area: float
    negative_area: float
    per_paw_peak_clearance: tuple[float, float, float, float]
    per_paw_min_clearance: tuple[float, float, float, float]
    prominent_peak_count: int
    valid: bool
    reasons: tuple[str, ...]
    excursion_samples: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class JumpAnalysisResult:
    policy_name: str
    policy_version: int
    intent_segment: JumpIntentSegment
    body_proxy_joints: tuple[str, str, str, str]
    paw_helpers: tuple[tuple[str, str], ...]
    thresholds: tuple[PawThreshold, ...]
    candidates: tuple[AirborneCandidate, ...]
    valid_bout: AirborneCandidate
    vertical_offsets: tuple[tuple[float, float], ...]
    analysis_start: float
    analysis_end: float
    fps: float

    def offset_at(self, time: float) -> float:
        for sample_time, value in self.vertical_offsets:
            if abs(float(sample_time) - float(time)) <= 1.0e-6:
                return float(value)
        return 0.0

    @property
    def raw_candidate_ranges(self) -> tuple[tuple[float, float], ...]:
        return tuple(
            (item.first_clear_frame, item.last_clear_frame)
            for item in self.candidates
        )


def relevant_jump_segments(
    action_control: str,
    analysis_start: float,
    analysis_end: float,
) -> tuple[JumpIntentSegment, ...]:
    """Return live ``movement/jump`` intent segments intersecting context.

    Merely having a registered ``jump`` tag does not activate Jump preparation;
    the tag must actually be keyed in the selected Action Control.  Logical tag
    indices are read from the live sparse array and never hard-coded.
    """

    action_control = clip_manager.require_node(
        action_control, clip_manager.ACTION_CONTROL_NODE_TYPE, "Action Style"
    )
    interface = action_interface.NodeInterface(action_control)
    group_map = interface.getActionGroupsIndexMap() or {}
    movement = [
        int(index)
        for index, name in group_map.items()
        if str(name).strip().casefold() == "movement"
    ]
    if len(movement) != 1:
        if movement:
            raise JumpAutomaticUnavailable(
                "Jump Root Motion: movement Action Group is ambiguous."
            )
        return ()
    group_index = movement[0]
    if interface.getActionGroupEnabled(group_index) is False:
        return ()
    group_plug = interface.getValidActionGroupsPlugName(group_index)
    tag_indices = cmds.getAttr(
        f"{group_plug}.actionGroupTags", multiIndices=True
    ) or []
    jump_indices = [
        int(index)
        for index in tag_indices
        if str(cmds.getAttr(f"{group_plug}.actionGroupTags[{index}]") or "")
        .strip()
        .casefold()
        == "jump"
    ]
    if not jump_indices:
        return ()
    if len(jump_indices) != 1:
        raise JumpAutomaticUnavailable("Jump Root Motion: movement/jump tag is ambiguous.")
    jump_index = jump_indices[0]
    keys = sorted(interface.getKeyList(group_index) or [], key=lambda item: item.time)
    segments = []
    index = 0
    while index < len(keys):
        key = keys[index]
        if int(key.tag) != jump_index:
            index += 1
            continue
        start = float(key.time)
        cursor = index + 1
        while cursor < len(keys) and int(keys[cursor].tag) == jump_index:
            cursor += 1
        end = float(keys[cursor].time) if cursor < len(keys) else None
        if end is None:
            intersects = start <= float(analysis_end)
        else:
            intersects = end > float(analysis_start) and start <= float(analysis_end)
        if intersects:
            segments.append(JumpIntentSegment(start, end, group_index, jump_index))
        index = cursor
    return tuple(segments)


def jump_intent_fingerprint(
    action_control: str,
    analysis_start: float,
    analysis_end: float,
) -> tuple[tuple[float, float | None, int, int], ...]:
    return tuple(
        segment.fingerprint()
        for segment in relevant_jump_segments(
            action_control, analysis_start, analysis_end
        )
    )


def analyze_scene_if_needed(
    character: str,
    action_control: str,
    visualization: str,
    analysis_times: list[float],
    output_times: list[float],
    fps: float,
) -> JumpAnalysisResult | None:
    """Sample one live Character and return a strict Jump plan or ``None``."""

    if not analysis_times:
        raise JumpInfrastructureError("Jump Root Motion analysis has no context samples.")
    segments = relevant_jump_segments(
        action_control, analysis_times[0], analysis_times[-1]
    )
    if not segments:
        return None
    if len(segments) != 1:
        ranges = ", ".join(
            f"{item.start:g}-{item.end:g}" if item.end is not None else f"{item.start:g}-open"
            for item in segments
        )
        raise JumpAutomaticUnavailable(
            "Jump Root Motion unsupported: multiple relevant jump intent "
            f"segments detected ({ranges})."
        )
    torso_joints, paw_helpers = resolve_character_contract(character)
    samples = sample_scene(
        visualization, torso_joints, paw_helpers, analysis_times
    )
    result = analyze_samples(
        samples,
        fps=float(fps),
        intent_segment=segments[0],
        body_proxy_joints=torso_joints,
        paw_helpers=paw_helpers,
    )
    output_set = {round(float(time), 6) for time in output_times}
    offsets = tuple(
        (time, value)
        for time, value in result.vertical_offsets
        if round(float(time), 6) in output_set
    )
    return replace(result, vertical_offsets=offsets)


def resolve_character_contract(
    character: str,
) -> tuple[tuple[str, str, str, str], tuple[tuple[str, str], ...]]:
    """Resolve torso proxy and two helpers per paw through Character ownership."""

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    interface = character_interface.NodeInterface(character)
    gait = [_long(node) for node in (interface.getGaitingJoints() or [])]
    gait = [node for node in gait if node and cmds.objExists(node)]
    across = [_long(node) for node in (interface.getAcrossPairJoints() or [])]
    across = [node for node in across if node and cmds.objExists(node)]
    if len(gait) != 4:
        raise JumpAutomaticUnavailable(
            "Jump Root Motion requires exactly four authoritative gaiting joints; "
            f"found {len(gait)}."
        )
    torso = []
    helper_pairs = []
    for paw in gait:
        ancestors = _ancestors(paw)
        matches = [node for node in across if node in ancestors]
        if len(matches) != 1:
            raise JumpAutomaticUnavailable(
                "Jump Root Motion could not uniquely map a gaiting joint to its "
                f"across-pair proximal joint: {paw}"
            )
        torso.append(matches[0])
        helpers = []
        for child in cmds.listRelatives(paw, children=True, fullPath=True) or []:
            if cmds.nodeType(child) != "transform":
                continue
            shapes = cmds.listRelatives(child, shapes=True, fullPath=True) or []
            if any(cmds.nodeType(shape) == "locator" for shape in shapes):
                helpers.append(_long(child))
        if len(helpers) != 2:
            raise JumpAutomaticUnavailable(
                "Jump Root Motion paw helper ownership is incomplete or ambiguous: "
                f"{paw} has {len(helpers)} locator helpers."
            )
        helper_pairs.append(tuple(sorted(helpers)))
    if len(set(torso)) != 4:
        raise JumpAutomaticUnavailable(
            "Jump Root Motion torso proxy did not resolve to four unique proximal joints."
        )
    return tuple(torso), tuple(helper_pairs)


def sample_scene(
    visualization: str,
    torso_joints: tuple[str, str, str, str],
    paw_helpers: tuple[tuple[str, str], ...],
    times: list[float],
) -> tuple[JumpFrameSample, ...]:
    result = []
    for time in times:
        cmds.currentTime(float(time), edit=True)
        ground_y = _world_y(visualization)
        torso = sum(_world_y(node) for node in torso_joints) / 4.0 - ground_y
        clearances = tuple(
            min(_world_y(pair[0]), _world_y(pair[1])) - ground_y
            for pair in paw_helpers
        )
        values = (ground_y, torso, *clearances)
        if not all(math.isfinite(value) for value in values):
            raise JumpInfrastructureError(
                f"Jump Root Motion sampled non-finite Character data at frame {time:g}."
            )
        result.append(
            JumpFrameSample(float(time), ground_y, torso, clearances)
        )
    return tuple(result)


def analyze_samples(
    samples: tuple[JumpFrameSample, ...] | list[JumpFrameSample],
    fps: float,
    intent_segment: JumpIntentSegment,
    body_proxy_joints: tuple[str, str, str, str] = ("", "", "", ""),
    paw_helpers: tuple[tuple[str, str], ...] = (),
) -> JumpAnalysisResult:
    """Pure adaptive phase analysis and endpoint-chord extraction."""

    samples = tuple(sorted(samples, key=lambda item: item.time))
    if len(samples) < 3 or fps <= 0.0:
        raise JumpAutomaticUnavailable("Jump Root Motion has insufficient context samples.")
    if any(len(item.paw_clearances) != 4 for item in samples):
        raise JumpInfrastructureError("Jump Root Motion requires four paw clearance curves.")
    torso_values = [item.torso_relative_y for item in samples]
    body_height = statistics.median(torso_values)
    if not math.isfinite(body_height) or body_height <= 0.0:
        raise JumpInfrastructureError("Jump Root Motion torso proxy has no usable body scale.")

    thresholds = []
    for paw_index in range(4):
        values = [item.paw_clearances[paw_index] for item in samples]
        cutoff = _quantile(values, GROUNDED_LOWER_QUANTILE)
        grounded = [value for value in values if value <= cutoff]
        baseline = statistics.median(grounded)
        noise = _mad(grounded)
        clearance = max(
            body_height * CLEARANCE_BODY_HEIGHT_FRACTION,
            noise * CLEARANCE_NOISE_MAD_MULTIPLIER,
            1.0e-8,
        )
        thresholds.append(
            PawThreshold(
                baseline,
                noise,
                baseline + clearance,
                baseline + clearance * EXIT_HYSTERESIS_RATIO,
            )
        )

    candidates = _candidate_bouts(samples, tuple(thresholds), fps)
    search_start = intent_segment.start - fps * SEARCH_PADDING_SECONDS
    search_end = (
        intent_segment.end + fps * SEARCH_PADDING_SECONDS
        if intent_segment.end is not None
        else samples[-1].time
    )
    candidates = [
        item
        for item in candidates
        if item.last_clear_frame >= search_start
        and item.first_clear_frame <= search_end
    ]

    outside_intent = [
        item.torso_relative_y
        for item in samples
        if item.time < intent_segment.start
        or (intent_segment.end is not None and item.time >= intent_segment.end)
    ]
    torso_noise = _mad(outside_intent or torso_values)
    peak_threshold = max(
        body_height * TRAVERSAL_PEAK_BODY_HEIGHT_FRACTION,
        torso_noise * TRAVERSAL_PEAK_NOISE_MAD_MULTIPLIER,
        1.0e-8,
    )
    negative_tolerance = max(
        body_height * NEGATIVE_NOISE_BODY_HEIGHT_FRACTION,
        torso_noise * NEGATIVE_NOISE_MAD_MULTIPLIER,
        1.0e-8,
    )
    classified = tuple(
        _classify_candidate(
            candidate,
            samples,
            fps,
            peak_threshold,
            negative_tolerance,
        )
        for candidate in candidates
    )
    valid = [item for item in classified if item.valid]
    if not valid:
        summary = _candidate_summary(classified)
        raise JumpAutomaticUnavailable(
            "Jump Root Motion unsupported: no valid airborne traversal bout found."
            + (f" Candidates: {summary}." if summary else "")
        )
    if len(valid) > 1:
        ranges = ", ".join(
            f"{item.first_clear_frame:g}-{item.first_support_frame:g}"
            for item in valid
        )
        raise JumpAutomaticUnavailable(
            "Jump Root Motion unsupported: multiple valid traversal bouts "
            f"detected ({ranges})."
        )
    chosen = valid[0]
    offsets = []
    excursion = dict(chosen.excursion_samples)
    for sample in samples:
        value = float(excursion.get(sample.time, 0.0))
        offsets.append((sample.time, value))
    if abs(dict(offsets).get(chosen.first_clear_frame, 0.0)) > 1.0e-8:
        raise JumpInfrastructureError("Jump Root Motion takeoff endpoint is not zero.")
    if abs(dict(offsets).get(chosen.first_support_frame, 0.0)) > 1.0e-8:
        raise JumpInfrastructureError("Jump Root Motion first-support endpoint is not zero.")
    return JumpAnalysisResult(
        policy_name=POLICY_NAME,
        policy_version=POLICY_VERSION,
        intent_segment=intent_segment,
        body_proxy_joints=body_proxy_joints,
        paw_helpers=paw_helpers,
        thresholds=tuple(thresholds),
        candidates=classified,
        valid_bout=chosen,
        vertical_offsets=tuple(offsets),
        analysis_start=samples[0].time,
        analysis_end=samples[-1].time,
        fps=float(fps),
    )


def _candidate_bouts(
    samples: tuple[JumpFrameSample, ...],
    thresholds: tuple[PawThreshold, ...],
    fps: float,
) -> list[AirborneCandidate]:
    result = []
    active_start = None
    last_clear = None
    for sample in samples:
        enter = all(
            value > threshold.enter_clearance
            for value, threshold in zip(sample.paw_clearances, thresholds)
        )
        remain = all(
            value > threshold.exit_clearance
            for value, threshold in zip(sample.paw_clearances, thresholds)
        )
        if active_start is None and enter:
            active_start = sample.time
            last_clear = sample.time
        elif active_start is not None and remain:
            last_clear = sample.time
        elif active_start is not None:
            result.append(
                _new_candidate(
                    samples,
                    active_start,
                    last_clear,
                    sample.time,
                    fps,
                )
            )
            active_start = last_clear = None
    if active_start is not None:
        result.append(
            _new_candidate(
                samples,
                active_start,
                last_clear,
                None,
                fps,
                ("InsufficientContext: no following support sample.",),
            )
        )
    return result


def _new_candidate(
    samples: tuple[JumpFrameSample, ...],
    first_clear: float,
    last_clear: float,
    first_support: float | None,
    fps: float,
    reasons: tuple[str, ...] = (),
) -> AirborneCandidate:
    relevant = [
        item for item in samples if first_clear <= item.time <= last_clear
    ]
    peaks = tuple(
        max(item.paw_clearances[index] for item in relevant)
        for index in range(4)
    )
    minima = tuple(
        min(item.paw_clearances[index] for item in relevant)
        for index in range(4)
    )
    end = first_support if first_support is not None else samples[-1].time
    return AirborneCandidate(
        first_clear,
        last_clear,
        first_support,
        (end - first_clear) / fps,
        None,
        0.0,
        0.0,
        0.0,
        0.0,
        peaks,
        minima,
        0,
        False,
        reasons,
    )


def _classify_candidate(
    candidate: AirborneCandidate,
    samples: tuple[JumpFrameSample, ...],
    fps: float,
    peak_threshold: float,
    negative_tolerance: float,
) -> AirborneCandidate:
    reasons = list(candidate.reasons)
    if candidate.first_support_frame is None:
        return replace(candidate, reasons=tuple(reasons), valid=False)
    if candidate.duration_seconds + 1.0e-9 < MIN_AIRBORNE_SECONDS:
        reasons.append(
            f"duration {candidate.duration_seconds:.4g}s is below "
            f"{MIN_AIRBORNE_SECONDS:.4g}s"
        )
    relevant = [
        item
        for item in samples
        if candidate.first_clear_frame <= item.time <= candidate.first_support_frame
    ]
    if len(relevant) < 2:
        reasons.append("InsufficientContext: missing endpoint samples")
        return replace(candidate, reasons=tuple(reasons), valid=False)
    start_value = relevant[0].torso_relative_y
    end_value = relevant[-1].torso_relative_y
    span = relevant[-1].time - relevant[0].time
    excursion = []
    for item in relevant:
        alpha = (item.time - relevant[0].time) / span if span else 0.0
        chord = start_value + (end_value - start_value) * alpha
        excursion.append((item.time, item.torso_relative_y - chord))
    peak_frame, peak = max(excursion, key=lambda item: item[1])
    minimum = min(value for _time, value in excursion)
    positive_area = sum(max(0.0, value) for _time, value in excursion) / fps
    negative_area = sum(max(0.0, -value) for _time, value in excursion) / fps
    peak_mask = [
        value >= peak * PROMINENT_PEAK_FRACTION and peak > 0.0
        for _time, value in excursion
    ]
    prominent_peak_count = sum(
        bool(flag and (index == 0 or not peak_mask[index - 1]))
        for index, flag in enumerate(peak_mask)
    )
    if peak < peak_threshold:
        reasons.append(
            f"peak {peak:.6g} is below adaptive traversal threshold {peak_threshold:.6g}"
        )
    if peak_frame in (relevant[0].time, relevant[-1].time):
        reasons.append("apex is not inside the airborne interval")
    if minimum < -negative_tolerance:
        reasons.append(
            f"meaningful negative lobe {minimum:.6g} exceeds tolerance {-negative_tolerance:.6g}"
        )
    if (
        negative_area > 0.0
        and positive_area < negative_area * POSITIVE_AREA_DOMINANCE_RATIO
    ):
        reasons.append("positive traversal excursion is not dominant")
    if prominent_peak_count > 1:
        reasons.append(
            f"airborne excursion has {prominent_peak_count} separated dominant peaks"
        )
    normalized = tuple(
        (time, 0.0 if abs(value) <= negative_tolerance and value < 0.0 else value)
        for time, value in excursion
    )
    return replace(
        candidate,
        peak_frame=peak_frame,
        peak_excursion=peak,
        minimum_excursion=minimum,
        positive_area=positive_area,
        negative_area=negative_area,
        prominent_peak_count=prominent_peak_count,
        valid=not reasons,
        reasons=tuple(reasons),
        excursion_samples=normalized,
    )


def _candidate_summary(candidates: tuple[AirborneCandidate, ...]) -> str:
    return "; ".join(
        f"{item.first_clear_frame:g}-{item.last_clear_frame:g}: "
        + ("valid" if item.valid else ", ".join(item.reasons) or "invalid")
        for item in candidates
    )


def _quantile(values: list[float], fraction: float) -> float:
    ordered = sorted(float(value) for value in values)
    position = (len(ordered) - 1) * float(fraction)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    alpha = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * alpha


def _mad(values: list[float]) -> float:
    if not values:
        return 0.0
    center = statistics.median(values)
    return statistics.median(abs(float(value) - center) for value in values)


def _world_y(node: str) -> float:
    value = cmds.xform(node, query=True, worldSpace=True, translation=True)
    return float(value[1])


def _long(node: str) -> str:
    return (cmds.ls(node, long=True) or [""])[0] if node else ""


def _ancestors(node: str) -> tuple[str, ...]:
    result = []
    current = _long(node)
    while current:
        parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
        current = _long(parents[0]) if parents else ""
        if current:
            result.append(current)
    return tuple(result)
