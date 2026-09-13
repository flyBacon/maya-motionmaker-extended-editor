"""Condition-aware Delete cleanup, lightweight Path checks and atomic Undo."""

import time

from timeline_fixture import *

from motionmaker_extended import (
    authoring_batch,
    clip_delete,
    path_authoring,
    pose_keys,
)


def key_pairs(curve):
    times = cmds.keyframe(curve, query=True, timeChange=True) or []
    values = cmds.keyframe(curve, query=True, valueChange=True) or []
    return tuple((float(t), float(v)) for t, v in zip(times, values))


def without_range(pairs, start, end):
    return tuple(row for row in pairs if not float(start) <= row[0] <= float(end))


def snapshot_pairs(curves):
    return {curve: key_pairs(curve) for curve in curves if cmds.objExists(curve)}


def assert_pairs(snapshot):
    assert all(key_pairs(curve) == pairs for curve, pairs in snapshot.items())


def action_snapshot():
    ranges = tuple(cm.action_style_time_ranges(a))
    groups = []
    interface = ai.NodeInterface(a)
    for group in sorted(interface.getActionGroupsIndexMap() or {}):
        plug = interface.getKeysPlugName(group)
        indices = cmds.getAttr(plug, multiIndices=True) or []
        groups.append(
            (
                group,
                tuple(
                    (
                        index,
                        float(cmds.getAttr(f"{plug}[{index}].ks")),
                        int(cmds.getAttr(f"{plug}[{index}].ktag")),
                    )
                    for index in indices
                ),
            )
        )
    return ranges, tuple(groups)


# A normal generated-but-unextracted Clip shares a Character that already has
# a Guide and canonical rig for A/B/C. Its own persistent segment is absent, so
# Delete must not enter either Root Motion cleanup path.
plain = m.add("Plain", g, a, 205, 216)  # reserved 181..240
plain_timing = m.timing(plain)
joint_curve = next(iter(tr._curves(joints[0], ("translateX",))))
for frame, value in ((181, 81), (205, 105), (216, 116), (240, 140)):
    cmds.setKeyframe(
        joints[0],
        attribute="translateX",
        time=frame,
        value=value,
        inTangentType="auto",
        outTangentType="auto",
    )
path_curve = next(iter(tr._curves(p, ("translateX",))))
for frame, value in ((180, -18), (181, 18), (205, 25), (216, 16), (240, 24), (241, -24)):
    cmds.setKeyframe(
        p,
        attribute="translateX",
        time=frame,
        value=value,
        inTangentType="auto",
        outTangentType="auto",
    )
cmds.keyTangent(path_curve, edit=True, weightedTangents=True)

plain_path_before = key_pairs(path_curve)
plain_joint_before = key_pairs(joint_curve)
guide_before_plain = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)
prepared_before_plain = cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR)
action_before_plain = action_snapshot()
record_count = len(m.records)

calls = {"clear": 0, "guide": 0, "prepared_lookup": 0, "canonical": 0, "preflight": 0}
real_clear = pose_keys.delete_clip_keys
real_guide_delete = rg.delete_for_record
real_prepared_lookup = rm.prepared_root_for_record
real_canonical_delete = rm.delete_prepared_for_record
real_preflight = tr.preflight


def counted_clear(*args, **kwargs):
    calls["clear"] += 1
    return real_clear(*args, **kwargs)


def forbidden_guide(*_args, **_kwargs):
    calls["guide"] += 1
    raise AssertionError("Unextracted Delete entered Guide cleanup")


def forbidden_prepared_lookup(*_args, **_kwargs):
    calls["prepared_lookup"] += 1
    raise AssertionError("Unextracted Delete scanned canonical prepared roots")


def forbidden_canonical(*_args, **_kwargs):
    calls["canonical"] += 1
    raise AssertionError("Unbaked Delete entered canonical cleanup")


def forbidden_preflight(*_args, **_kwargs):
    calls["preflight"] += 1
    raise AssertionError("Delete used Timeline relocation preflight")


pose_keys.delete_clip_keys = counted_clear
rg.delete_for_record = forbidden_guide
rm.prepared_root_for_record = forbidden_prepared_lookup
rm.delete_prepared_for_record = forbidden_canonical
tr.preflight = forbidden_preflight
cmds.undoInfo(state=True)
cmds.flushUndo()
started = time.perf_counter()
try:
    plain_result = clip_delete.delete_clip(m, plain)
finally:
    unprepared_seconds = time.perf_counter() - started
    pose_keys.delete_clip_keys = real_clear
    rg.delete_for_record = real_guide_delete
    rm.prepared_root_for_record = real_prepared_lookup
    rm.delete_prepared_for_record = real_canonical_delete
    tr.preflight = real_preflight

assert calls == {"clear": 1, "guide": 0, "prepared_lookup": 0, "canonical": 0, "preflight": 0}
assert not plain_result.had_guide_segment
assert not plain_result.had_prepared_range
assert not plain_result.guide_removed
assert not plain_result.canonical_removed
assert plain_result.source_key_count > 0
assert plain_result.path_key_count == 4
assert plain.record_id not in {record.record_id for record in m.records}
assert key_pairs(path_curve) == without_range(
    plain_path_before, plain_timing.reserved_start, plain_timing.reserved_end
)
assert key_pairs(joint_curve) == without_range(
    plain_joint_before, plain_timing.reserved_start, plain_timing.reserved_end
)
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_before_plain
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == prepared_before_plain
assert action_snapshot() == action_before_plain
assert cmds.undoInfo(query=True, undoName=True) == clip_delete.CHUNK
cmds.undo()
m.load()
assert len(m.records) == record_count
assert key_pairs(path_curve) == plain_path_before
assert key_pairs(joint_curve) == plain_joint_before
cmds.redo()
m.load()
assert plain.record_id not in {record.record_id for record in m.records}
cmds.undo()
m.load()

# An Extracted-but-unbaked Clip has a Guide segment but no prepared entry. The
# metadata-only lookup may run, while canonical hierarchy cleanup must not.
guide_only = m.add("GuideOnly", g, a, 265, 276)  # reserved 241..300
rg.create_or_update(
    guide_only,
    m.resolve(guide_only),
    v,
    [
        rg.GuideSample(frame, (frame * 0.1, 0.0, frame * 0.2), frame * 0.01)
        for frame in range(265, 277)
    ],
    {},
)
assert rg.has_segment(guide, guide_only)
assert all(
    entry.get("record_id") != guide_only.record_id
    for entry in rm._prepared_entries(root)
)
calls = {"guide": [], "lookup": [], "canonical": 0}


def guide_only_delete(record):
    calls["guide"].append(record.record_id)
    return real_guide_delete(record)


def guide_only_lookup(manager, record):
    calls["lookup"].append(record.record_id)
    return real_prepared_lookup(manager, record)


def guide_only_canonical(*_args, **_kwargs):
    calls["canonical"] += 1
    raise AssertionError("Unbaked Delete entered canonical hierarchy cleanup")


rg.delete_for_record = guide_only_delete
rm.prepared_root_for_record = guide_only_lookup
rm.delete_prepared_for_record = guide_only_canonical
cmds.flushUndo()
try:
    guide_only_result = clip_delete.delete_clip(m, guide_only)
finally:
    rg.delete_for_record = real_guide_delete
    rm.prepared_root_for_record = real_prepared_lookup
    rm.delete_prepared_for_record = real_canonical_delete
assert calls == {
    "guide": [guide_only.record_id],
    "lookup": [guide_only.record_id],
    "canonical": 0,
}
assert guide_only_result.had_guide_segment
assert not guide_only_result.had_prepared_range
assert guide_only_result.guide_removed
assert not guide_only_result.canonical_removed
cmds.undo()
m.load()
assert rg.has_segment(guide, guide_only)
cmds.redo()
m.load()
assert guide_only.record_id not in {record.record_id for record in m.records}
cmds.undo()
m.load()

# A fully Extracted+Baked Clip conditionally enters both authoritative cleanup
# helpers. Only target key intervals disappear; other Clip pairs remain exact.
target = m.get(ids[1])
target_timing = m.timing(target)
path_curves = tr._curves(p) | {
    curve
    for shape in (cmds.listRelatives(p, shapes=True, fullPath=True) or [])
    for curve in tr._curves(shape)
}
joint_curves = {curve for joint in joints for curve in tr._curves(joint)}
guide_curves = tr._curves(guide)
canonical_curves = {
    curve
    for node in [root, *exported]
    for curve in tr._curves(node)
}
source_before = snapshot_pairs(joint_curves)
path_before = snapshot_pairs(path_curves)
guide_pairs_before = snapshot_pairs(guide_curves)
canonical_before = snapshot_pairs(canonical_curves)
visual_before = snapshot_pairs(tr._curves(v))
metadata_before = cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR)
guide_metadata_before = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)
prepared_metadata_before = cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR)
action_before = action_snapshot()
node_ids = {node: cm.node_uuid(node) for node in (c, g, p, v, guide, root, *exported)}

calls = {"guide": [], "lookup": [], "canonical": []}


def counted_guide(record):
    calls["guide"].append(record.record_id)
    return real_guide_delete(record)


def counted_lookup(manager, record):
    calls["lookup"].append(record.record_id)
    return real_prepared_lookup(manager, record)


def counted_canonical(manager, record, **kwargs):
    calls["canonical"].append(record.record_id)
    return real_canonical_delete(manager, record, **kwargs)


rg.delete_for_record = counted_guide
rm.prepared_root_for_record = counted_lookup
rm.delete_prepared_for_record = counted_canonical
cmds.flushUndo()
try:
    baked_result = clip_delete.delete_clip(m, target)
finally:
    rg.delete_for_record = real_guide_delete
    rm.prepared_root_for_record = real_prepared_lookup
    rm.delete_prepared_for_record = real_canonical_delete

assert calls == {
    "guide": [target.record_id],
    "lookup": [target.record_id],
    "canonical": [target.record_id],
}, calls
assert baked_result.had_guide_segment and baked_result.guide_removed
assert baked_result.had_prepared_range and baked_result.canonical_removed
assert target.record_id not in {record.record_id for record in m.records}
for curve, pairs in source_before.items():
    assert key_pairs(curve) == without_range(
        pairs, target_timing.reserved_start, target_timing.reserved_end
    )
for curve, pairs in path_before.items():
    assert key_pairs(curve) == without_range(
        pairs, target_timing.reserved_start, target_timing.reserved_end
    )
for curve, pairs in guide_pairs_before.items():
    assert key_pairs(curve) == without_range(
        pairs, target.start_frame, target.end_frame
    )
for curve, pairs in canonical_before.items():
    assert key_pairs(curve) == without_range(
        pairs, target.start_frame, target.end_frame
    )
assert_pairs(visual_before)  # intentionally skipped: no cheap cleanup service/state
assert target.record_id not in rg.metadata_for(guide)["segments"]
assert all(
    entry.get("record_id") != target.record_id
    for entry in rm._prepared_entries(root)
)
assert action_snapshot() == action_before  # ambiguous auxiliary data is retained
assert all(cmds.objExists(node) and cm.node_uuid(node) == uuid for node, uuid in node_ids.items())
assert target.record_id in m.exporter_mappings  # existing exporter tombstone policy
assert cmds.undoInfo(query=True, undoName=True) == clip_delete.CHUNK

cmds.undo()
m.load()
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == guide_metadata_before
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == prepared_metadata_before
assert_pairs(source_before)
assert_pairs(path_before)
assert_pairs(guide_pairs_before)
assert_pairs(canonical_before)
cmds.redo()
m.load()
assert target.record_id not in {record.record_id for record in m.records}
cmds.undo()
m.load()

# A single-service failure after conditional cleanup rolls back record, Path,
# Guide and canonical data through the same named Maya transaction.
cmds.flushUndo()
try:
    clip_delete.delete_clip(
        m,
        target,
        failure_hook=lambda stage: (
            (_ for _ in ()).throw(RuntimeError("injected conditional failure"))
            if stage == "canonical"
            else None
        ),
    )
except RuntimeError as exc:
    assert "conditional failure" in str(exc)
else:
    raise AssertionError("Expected single Delete rollback")
m.load()
assert m.get(target.record_id).name == target.name
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == metadata_before
assert_pairs(source_before)
assert_pairs(path_before)
assert_pairs(guide_pairs_before)
assert_pairs(canonical_before)

# Mixed-state batch calls the same service per record. Only the baked record
# enters Guide/canonical cleanup, and failure in the plain record restores it.
batch_records = [m.get(ids[0]), m.get(plain.record_id)]
batch_metadata = cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR)
batch_guide = cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR)
batch_prepared = cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR)
batch_pairs = snapshot_pairs(set(all_curves) | {path_curve, joint_curve})
calls = {"guide": [], "lookup": [], "canonical": []}
rg.delete_for_record = counted_guide
rm.prepared_root_for_record = counted_lookup
rm.delete_prepared_for_record = counted_canonical
cmds.flushUndo()
try:
    authoring_batch.run_records(
        m,
        "MotionMaker Extended Delete Clips",
        [record.record_id for record in batch_records],
        lambda record: clip_delete.delete_clip(m, record),
    )
finally:
    rg.delete_for_record = real_guide_delete
    rm.prepared_root_for_record = real_prepared_lookup
    rm.delete_prepared_for_record = real_canonical_delete
assert calls == {
    "guide": [batch_records[0].record_id],
    "lookup": [batch_records[0].record_id],
    "canonical": [batch_records[0].record_id],
}
assert cmds.undoInfo(query=True, undoName=True) == "MotionMaker Extended Delete Clips"
cmds.undo()
m.load()
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == batch_metadata
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == batch_guide
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == batch_prepared
assert_pairs(batch_pairs)
cmds.redo()
m.load()
assert all(
    record.record_id not in {item.record_id for item in m.records}
    for record in batch_records
)
cmds.undo()
m.load()

cmds.flushUndo()
try:
    authoring_batch.run_records(
        m,
        "MotionMaker Extended Delete Clips",
        [record.record_id for record in batch_records],
        lambda record: clip_delete.delete_clip(
            m,
            record,
            failure_hook=(
                (lambda stage: (_ for _ in ()).throw(RuntimeError("batch Delete failure")))
                if record.record_id == plain.record_id
                else None
            ),
        ),
    )
except RuntimeError as exc:
    assert "batch Delete failure" in str(exc)
else:
    raise AssertionError("Expected batch Delete rollback")
m.load()
assert cmds.getAttr(m.metadata_node + "." + cm.DATA_ATTR) == batch_metadata
assert cmds.getAttr(guide + "." + rg.GUIDE_METADATA_ATTR) == batch_guide
assert cmds.getAttr(root + "." + rm.EXPORT_PREPARED_RANGES_ATTR) == batch_prepared
assert_pairs(batch_pairs)

print(
    "PASS lightweight Clear/Path cleanup, weighted non-Step neighbours, "
    "conditional Guide/canonical paths, single/batch Undo and rollback; "
    f"unextracted_seconds={unprepared_seconds:.4f}",
    flush=True,
)
cmds.quit(force=True)
