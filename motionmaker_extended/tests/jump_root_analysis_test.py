"""Pure Jump phase/excursion regression using saved forensic curves."""

import csv
import os
import sys

import maya.standalone


maya.standalone.initialize()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import jump_root


FORENSIC = os.path.join(os.path.dirname(__file__), "fixtures", "jump")


def load_case(name, jump_start, jump_end):
    with open(os.path.join(FORENSIC, name + ".csv"), newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    helper_columns = [key for key in rows[0] if key.startswith("helper_")]
    paws = {}
    for column in helper_columns:
        basename = column.split("_", 2)[2][:-2]
        paw = "_".join(basename.split("_")[:2])
        paws.setdefault(paw, []).append(column)
    assert len(paws) == 4 and all(len(columns) == 2 for columns in paws.values())
    samples = []
    for row in rows:
        ground = float(row["visualization_y"])
        clearances = tuple(
            min(float(row[column]) for column in columns) - ground
            for _paw, columns in sorted(paws.items())
        )
        samples.append(
            jump_root.JumpFrameSample(
                float(row["frame"]),
                ground,
                float(row["torso_center_residual_y"]),
                clearances,
            )
        )
    return samples, jump_root.JumpIntentSegment(jump_start, jump_end, 0, 1)


# Endpoint chord supports differing endpoints and includes both zero endpoints.
synthetic = []
for frame, torso, clearance in (
    (0, 10.0, 0.0),
    (1, 10.0, 0.0),
    (2, 10.0, 0.0),
    (3, 10.0, 0.0),
    (4, 10.0, 0.0),
    (5, 10.0, 0.0),
    (6, 10.0, 0.0),
    (7, 10.0, 0.0),
    (8, 10.0, 0.0),
    (9, 10.0, 0.0),
    (10, 10.0, 0.0),
    (11, 10.0, 0.0),
    (12, 10.0, 0.0),
    (13, 10.0, 0.0),
    (14, 10.0, 0.0),
    (15, 10.0, 0.0),
    (16, 10.0, 0.0),
    (17, 10.0, 0.0),
    (18, 10.0, 0.0),
    (19, 10.0, 0.0),
    (20, 10.0, 0.0),
    (21, 10.0, 0.0),
    (22, 10.0, 0.0),
    (23, 10.0, 0.0),
    (24, 10.0, 0.0),
    (25, 10.0, 0.0),
    (26, 10.0, 0.0),
    (27, 10.0, 0.0),
    (28, 10.0, 0.0),
    (29, 10.0, 0.0),
    (30, 10.0, 0.0),
    (31, 11.0, 1.0),
    (32, 14.0, 1.0),
    (33, 17.0, 1.0),
    (34, 16.0, 1.0),
    (35, 15.0, 1.0),
    (36, 14.0, 0.0),
    (37, 14.0, 0.0),
):
    synthetic.append(
        jump_root.JumpFrameSample(frame, 0.0, torso, (clearance,) * 4)
    )
synthetic_result = jump_root.analyze_samples(
    synthetic,
    24.0,
    jump_root.JumpIntentSegment(30.0, 37.0, 0, 1),
)
assert synthetic_result.valid_bout.first_clear_frame == 31.0
assert synthetic_result.valid_bout.first_support_frame == 36.0
assert synthetic_result.offset_at(31.0) == 0.0
assert synthetic_result.offset_at(36.0) == 0.0
assert synthetic_result.valid_bout.peak_excursion > 4.0


def negative_lobe_fixture(late_value):
    samples = []
    for frame in range(41):
        torso = 100.0
        clearance = 0.0
        if 30 <= frame <= 35:
            clearance = 10.0
            torso = {
                30: 100.0,
                31: 103.0,
                32: 108.0,
                33: 105.0,
                34: 102.0,
                35: float(late_value),
            }[frame]
        samples.append(
            jump_root.JumpFrameSample(
                float(frame), 0.0, torso, (clearance,) * 4
            )
        )
    return samples


# Adaptive numerical tolerance may normalize a tiny negative endpoint-chord
# sample, but it may never silently clamp a meaningful negative lobe.
tiny_negative = jump_root.analyze_samples(
    negative_lobe_fixture(99.8),
    24.0,
    jump_root.JumpIntentSegment(29.0, 38.0, 0, 1),
)
assert tiny_negative.valid_bout.valid
assert tiny_negative.offset_at(35.0) == 0.0

try:
    jump_root.analyze_samples(
        negative_lobe_fixture(98.0),
        24.0,
        jump_root.JumpIntentSegment(29.0, 38.0, 0, 1),
    )
except jump_root.JumpRootError as exc:
    assert "negative lobe" in str(exc)
else:
    raise AssertionError("Meaningful negative lobe unexpectedly produced a Jump plan")


flat, intent = load_case("flat_jump", 70.0, 110.0)
flat_result = jump_root.analyze_samples(flat, 24.0, intent)
assert (80.0, 90.0) in flat_result.raw_candidate_ranges
assert (94.0, 97.0) in flat_result.raw_candidate_ranges
assert flat_result.valid_bout.first_clear_frame == 80.0
assert flat_result.valid_bout.first_support_frame == 91.0
assert abs(flat_result.valid_bout.peak_excursion - 11.4176549) < 1.0e-3
assert flat_result.offset_at(80.0) == 0.0
assert flat_result.offset_at(91.0) == 0.0
secondary = next(
    item for item in flat_result.candidates if item.first_clear_frame == 94.0
)
assert not secondary.valid
assert secondary.peak_excursion == 0.0


short, intent = load_case("flat_jump_short_tag", 80.0, 100.0)
try:
    jump_root.analyze_samples(short, 24.0, intent)
except jump_root.JumpRootError as exc:
    assert "no valid airborne" in str(exc)
else:
    raise AssertionError("Short-tag fixture unexpectedly produced a Jump plan")


long_case, intent = load_case("flat_jump_long_tag", 60.0, 120.0)
try:
    jump_root.analyze_samples(long_case, 24.0, intent)
except jump_root.JumpRootError as exc:
    assert "multiple valid" in str(exc)
    assert "70-80" in str(exc) and "103-108" in str(exc)
else:
    raise AssertionError("Long-tag fixture unexpectedly selected one bout")


elevated, intent = load_case("elevated_jump", 70.0, 110.0)
elevated_result = jump_root.analyze_samples(elevated, 24.0, intent)
assert len([item for item in elevated_result.candidates if item.valid]) == 1
for sample in elevated:
    expected = sample.ground_y + elevated_result.offset_at(sample.time)
    assert abs(expected - (sample.ground_y + elevated_result.offset_at(sample.time))) < 1.0e-12


# A candidate without a following support sample is rejected as insufficient context.
cut = tuple(item for item in flat if item.time <= 87.0)
try:
    jump_root.analyze_samples(cut, 24.0, intent)
except jump_root.JumpRootError as exc:
    assert "InsufficientContext" in str(exc)
else:
    raise AssertionError("Missing-support fixture unexpectedly produced a Jump plan")


print("MOTIONMAKER_EXTENDED_JUMP_ROOT_ANALYSIS_OK")
