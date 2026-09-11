"""Native Path mirroring, direction-offset geometry, isolation and Undo/Redo."""
import math

from timeline_fixture import *
from motionmaker_extended import path_authoring as pa


record = records[1]
timing = m.timing(record)
assert (timing.reserved_start, timing.reserved_end) == (61.0, 120.0)
shape = cmds.listRelatives(p, shapes=True, fullPath=True, type="momaPathLocator")[0]

# Production-like direction-offset curve: neighbours on both sides, weighted,
# and a stepped Post key. The value is a signed offset from Path direction.
for time, value in ((60, -5), (61, 20), (85, 20), (96, 20), (120, 20), (121, 9)):
    cmds.setKeyframe(
        shape,
        attribute="orientation",
        time=time,
        value=value,
        inTangentType="auto",
        outTangentType="auto",
    )
orientation_curve = cmds.listConnections(
    shape + ".orientation", source=True, destination=False, type="animCurve"
)[0]
cmds.keyTangent(orientation_curve, edit=True, weightedTangents=True)
cmds.keyTangent(
    orientation_curve, edit=True, time=(120, 120), outTangentType="step"
)

path_nodes = [p, shape]
path_curves = sorted(
    {
        curve
        for node in path_nodes
        for curve in (
            cmds.listConnections(node, source=True, destination=False, type="animCurve")
            or []
        )
    }
)
baseline = {curve: tr.curve_snapshot(curve) for curve in path_curves}
protected = {
    curve: tr.curve_snapshot(curve)
    for curve in all_curves
    if curve not in path_curves
}
metadata = {plug: cmds.getAttr(plug) for plug in raw_metadata}
identity = {node: cm.node_uuid(node) for node in [guide, root, *joints, *exported]}


def curve_plug(curve):
    return (
        cmds.listConnections(
            curve + ".output", source=False, destination=True, plugs=True
        )
        or []
    )[0]


def key_map(snapshot):
    return {key[0]: key for key in snapshot["keys"]}


def facing_vector():
    x1 = cmds.getAttr(p + ".translateX", time=85)
    x2 = cmds.getAttr(p + ".translateX", time=96)
    z1 = cmds.getAttr(p + ".translateZ", time=85)
    z2 = cmds.getAttr(p + ".translateZ", time=96)
    offset = cmds.getAttr(shape + ".orientation", time=85)
    heading = math.atan2(x2 - x1, z2 - z1) + math.radians(offset)
    return math.sin(heading), math.cos(heading)


def run(axis, translation):
    before_facing = facing_vector()
    cmds.currentTime(42)
    cmds.select(guide, replace=True)
    selection = cmds.ls(selection=True, long=True)
    cmds.flushUndo()
    result = pa.mirror_clip_path(m, record.record_id, axis)
    assert result.axis == axis
    assert result.start == 61 and result.end == 120
    assert result.key_count > 0
    assert any(channel.endswith("." + translation) for channel in result.channels)
    assert any(channel.endswith(".orientation") for channel in result.channels)
    assert cmds.undoInfo(query=True, undoName=True) == pa.MIRROR_CHUNK
    assert cmds.currentTime(query=True) == 42
    assert cmds.ls(selection=True, long=True) == selection

    mirrored = {curve: tr.curve_snapshot(curve) for curve in path_curves}
    for curve in path_curves:
        plug = curve_plug(curve)
        should_flip = plug.endswith("." + translation) or plug.endswith(".orientation")
        if not should_flip:
            assert tr._equivalent(baseline[curve], mirrored[curve]), plug
            continue
        old_keys = key_map(baseline[curve])
        new_keys = key_map(mirrored[curve])
        assert old_keys.keys() == new_keys.keys()
        for time, old_key in old_keys.items():
            new_key = new_keys[time]
            if 61 <= time <= 120:
                assert tr._equivalent(new_key[1], -old_key[1]), (plug, time)
            else:
                assert tr._equivalent(old_key, new_key), (plug, time)
    assert key_map(mirrored[orientation_curve])[120][3]["outTangentType"] == "step"

    after_facing = facing_vector()
    expected_facing = (
        (-before_facing[0], before_facing[1])
        if axis == "Z"
        else (before_facing[0], -before_facing[1])
    )
    assert all(
        math.isclose(actual, expected, abs_tol=1.0e-9)
        for actual, expected in zip(after_facing, expected_facing)
    )
    assert all(
        tr._equivalent(snapshot, tr.curve_snapshot(curve))
        for curve, snapshot in protected.items()
    )
    assert all(cmds.getAttr(plug) == value for plug, value in metadata.items())
    assert all(cm.node_uuid(node) == value for node, value in identity.items())

    cmds.undo()
    assert all(
        tr._equivalent(snapshot, tr.curve_snapshot(curve))
        for curve, snapshot in baseline.items()
    )
    cmds.redo()
    assert all(
        tr._equivalent(snapshot, tr.curve_snapshot(curve))
        for curve, snapshot in mirrored.items()
    )
    cmds.undo()
    return result


z_result = run("Z", "translateX")
x_result = run("X", "translateZ")
assert not any(channel.endswith(".translateZ") for channel in z_result.channels)
assert not any(channel.endswith(".translateX") for channel in x_result.channels)

print(
    "PASS Z/X native scaleKey mirror, facing offset, weighted Step boundaries, "
    "unrelated data, selection/time and one Undo/Redo",
    flush=True,
)
cmds.quit(force=True)
