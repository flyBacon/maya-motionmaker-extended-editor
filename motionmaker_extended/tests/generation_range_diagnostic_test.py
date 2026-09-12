"""Generator generation_range is diagnostic; concrete Visualization keys win."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

from motionmaker_extended import root_motion


cmds.file(new=True, force=True)
cmds.loadPlugin("motionMaker", quiet=True)
visualization = cmds.createNode("transform", name="far_range_visualization")
start, end = 561.0, 660.0
for frame in range(int(start), int(end) + 1):
    for channel, scale in (
        ("translateX", 0.01),
        ("translateY", 0.0),
        ("translateZ", 0.02),
        ("rotateY", 0.1),
    ):
        cmds.setKeyframe(
            visualization,
            attribute=channel,
            time=frame,
            value=frame * scale,
        )

native_motion_maker = root_motion.cmds.motionMaker


def mismatched_generation_range(_generator, **kwargs):
    assert kwargs == {"info": "generation_range"}
    return [3001.0, 3135.0]


root_motion.cmds.motionMaker = mismatched_generation_range
try:
    warnings = root_motion.validate_visualization_coverage(
        "far_range_generator", visualization, start, end
    )
    assert any("3001-3135 vs 561-660" in warning for warning in warnings)
    assert any("diagnostic only" in warning for warning in warnings)

    # Concrete owned output remains authoritative and strict.
    cmds.cutKey(
        visualization,
        attribute="translateX",
        time=(600, 600),
        clear=True,
    )
    try:
        root_motion.validate_visualization_coverage(
            "far_range_generator", visualization, start, end
        )
    except root_motion.RootMotionError as error:
        assert "translateX missing 1 sampled frame" in str(error)
    else:
        raise AssertionError("Missing per-frame Visualization data must remain fatal")
finally:
    root_motion.cmds.motionMaker = native_motion_maker

print(
    "PASS far generation_range mismatch is diagnostic while concrete output keys stay strict",
    flush=True,
)
cmds.quit(force=True)
