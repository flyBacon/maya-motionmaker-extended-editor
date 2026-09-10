"""Isolated transform/pivot fixtures for Ground Root Motion preparation."""

import math
import os
import sys

import maya.standalone


maya.standalone.initialize()


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import root_motion


def yaw_matrix(yaw, translate=(0.0, 0.0, 0.0)):
    radians = math.radians(yaw)
    cosine = math.cos(radians)
    sine = math.sin(radians)
    return [
        cosine, 0.0, -sine, 0.0,
        0.0, 1.0, 0.0, 0.0,
        sine, 0.0, cosine, 0.0,
        translate[0], translate[1], translate[2], 1.0,
    ]


pivot = root_motion.RootPivot(
    local_x=0.0,
    local_z=20.0,
    gait_centroid_world=(0.0, 0.0, 20.0),
    root_reference_world=(0.0, 50.0, 0.0),
    reference_forward_world=(0.0, 0.0, 1.0),
)

# Straight locomotion retains the body-centred reference offset and generated Y.
straight = root_motion.root_samples_from_matrices(
    [1.0, 2.0],
    [yaw_matrix(0, (0, 3, 0)), yaw_matrix(0, (0, 4, 10))],
    pivot,
)
assert straight[0].translate == (0.0, 3.0, 20.0)
assert straight[1].translate == (0.0, 4.0, 30.0)

# Curved locomotion uses Visualization facing, not velocity/tangent inference.
curve = root_motion.root_samples_from_matrices(
    [1.0, 2.0],
    [yaw_matrix(0, (0, 0, 0)), yaw_matrix(90, (10, 7, 10))],
    pivot,
)
assert abs(curve[1].translate[0] - 30.0) < 1.0e-8
assert abs(curve[1].translate[1] - 7.0) < 1.0e-8
assert abs(curve[1].translate[2] - 10.0) < 1.0e-8
assert abs(curve[1].yaw_degrees - 90.0) < 1.0e-8

# Turn-in-place has near-zero Visualization translation but still produces yaw.
turn = root_motion.root_samples_from_matrices(
    [1.0, 2.0, 3.0],
    [
        yaw_matrix(0, (1, 0, 2)),
        yaw_matrix(90, (1, 0, 2)),
        yaw_matrix(180, (1, 0, 2)),
    ],
    pivot,
)
assert [sample.yaw_degrees for sample in turn] == [0.0, 90.0, 180.0]
assert turn[0].translate != turn[1].translate  # changed pivot, not fake velocity yaw

# ±180 crossing is continuous and does not insert a 340-degree backwards turn.
crossing = root_motion.root_samples_from_matrices(
    [1.0, 2.0, 3.0],
    [yaw_matrix(170), yaw_matrix(-170), yaw_matrix(-150)],
    pivot,
)
assert [round(sample.yaw_degrees) for sample in crossing] == [170, 190, 210]

# Inclusive and fractional output ranges are explicit.
assert root_motion.sample_times(1, 3) == [1.0, 2.0, 3.0]
assert root_motion.sample_times(1.25, 3.75) == [1.25, 2.25, 3.25, 3.75]

# Jump integration is a Y-only target-source addition. Ground samples are
# byte/value equivalent when no offsets are supplied; X/Z/yaw never change.
assert root_motion.apply_vertical_offsets(straight, None) is straight
jump = root_motion.apply_vertical_offsets(straight, {1.0: 0.0, 2.0: 6.25})
assert jump[0] == straight[0]
assert jump[1].translate == (
    straight[1].translate[0],
    straight[1].translate[1] + 6.25,
    straight[1].translate[2],
)
assert jump[1].yaw_degrees == straight[1].yaw_degrees

print("MOTIONMAKER_EXTENDED_ROOT_MOTION_MATH_OK")
