"""Stable Guide fingerprints and conservative legacy Prep compatibility."""

import json
import math
import os
import tempfile

from timeline_fixture import *


record = records[0]
start, end = float(record.start_frame), float(record.end_frame)
plug = guide + ".translateX"
curve = (cmds.listConnections(
    plug, source=True, destination=False, type="animCurve"
) or [""])[0]

# Exercise the authored representations reported in production: weighted,
# fixed, auto, Step, tangent lock and weight lock.  Bake makes this exact Guide
# the prepared truth before persistence is tested.
cmds.keyTangent(curve, edit=True, weightedTangents=True)
fixed_time = start + 2.0
cmds.keyTangent(
    plug,
    edit=True,
    time=(fixed_time, fixed_time),
    inTangentType="fixed",
    outTangentType="fixed",
    inAngle=12.3456789012,
    outAngle=-8.7654321098,
    inWeight=0.75,
    outWeight=1.25,
    lock=True,
    weightLock=True,
)
cmds.keyTangent(
    plug,
    edit=True,
    time=(start + 3.0, start + 3.0),
    inTangentType="auto",
    outTangentType="auto",
)
cmds.keyTangent(
    plug,
    edit=True,
    time=(end - 1.0, end - 1.0),
    outTangentType="step",
)
baked = rm.bake_root_motion(m, record)
assert baked.validation.passed
entry = next(
    value for value in rm._prepared_entries(root)
    if value.get("record_id") == record.record_id
)
assert entry["guide_signature_schema"] == rg.CURVE_SIGNATURE_SCHEMA
assert rm.preparation_state(m, record).state == rm.PREP_READY

stable_before = rg.curve_signature(guide, start, end)
legacy_before = rg.legacy_curve_signature(guide, start, end)
guide_uuid = cm.node_uuid(guide)
root_uuid = cm.node_uuid(root)
with tempfile.TemporaryDirectory(prefix="mme_prep_signature_") as directory:
    scene = os.path.join(directory, "ready_manual.ma")
    cmds.file(rename=scene)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(
        scene,
        open=True,
        force=True,
        executeScriptNodes=False,
        ignoreVersion=True,
        prompt=False,
    )
    reopened = cm.ClipManager()
    record = reopened.get(record.record_id)
    guide = rg.guide_for_record(record, required=True)
    root = rm.find_character_export_roots(reopened.resolve(record).character)[0]
    assert cm.node_uuid(guide) == guide_uuid
    assert cm.node_uuid(root) == root_uuid
    assert rg.curve_signature(guide, start, end) == stable_before
    assert rm.preparation_state(reopened, record).state == rm.PREP_READY
    assert cmds.keyTangent(
        plug, query=True, time=(fixed_time, fixed_time), lock=True
    ) == [True]
    assert cmds.keyTangent(
        plug, query=True, time=(fixed_time, fixed_time), weightLock=True
    ) == [True]
    assert cmds.keyTangent(
        plug, query=True, time=(end - 1.0, end - 1.0), outTangentType=True
    ) == ["step"]

# One-ULP changes in a key reproduce harmless native/ASCII round-trip tails.
plug = guide + ".translateX"
value = float(cmds.getAttr(plug, time=start))
cmds.setKeyframe(
    guide,
    attribute="translateX",
    time=start,
    value=math.nextafter(value, math.inf),
)
assert rg.curve_signature(guide, start, end) == stable_before
assert rm.preparation_state(reopened, record).state == rm.PREP_READY

# The first incoming side points outside this Clip. Maya demonstrably rebuilds
# its weighted handle (8.0 -> 0.0) on .ma reopen, while in-range evaluation is
# unchanged. A range-scoped semantic signature must therefore ignore that one
# outward side, but not any interior handle.
sampled_before = [
    float(cmds.getAttr(plug, time=time))
    for time in (start, start + 0.5, start + 1.0)
]
cmds.undoInfo(openChunk=True, chunkName="MME outward boundary signature probe")
cmds.keyTangent(
    plug,
    edit=True,
    time=(start, start),
    lock=False,
    weightLock=False,
    inTangentType="fixed",
    inAngle=37.0,
    inWeight=4.0,
)
cmds.undoInfo(closeChunk=True)
assert rg.curve_signature(guide, start, end) == stable_before
assert [
    float(cmds.getAttr(plug, time=time))
    for time in (start, start + 0.5, start + 1.0)
] == sampled_before
assert rm.preparation_state(reopened, record).state == rm.PREP_READY
cmds.undo()
assert rg.curve_signature(guide, start, end) == stable_before

# A real value edit and a real fixed-tangent shape edit remain hard Stale.
cmds.setKeyframe(
    guide,
    attribute="translateX",
    time=start + 1.0,
    value=float(cmds.getAttr(plug, time=start + 1.0)) + 0.01,
)
assert rm.preparation_state(reopened, record).state == rm.PREP_STALE
cmds.undo()
assert rm.preparation_state(reopened, record).state == rm.PREP_READY

in_angle = float(cmds.keyTangent(
    plug, query=True, time=(fixed_time, fixed_time), inAngle=True
)[0])
out_angle = float(cmds.keyTangent(
    plug, query=True, time=(fixed_time, fixed_time), outAngle=True
)[0])
in_weight = float(cmds.keyTangent(
    plug, query=True, time=(fixed_time, fixed_time), inWeight=True
)[0])
out_weight = float(cmds.keyTangent(
    plug, query=True, time=(fixed_time, fixed_time), outWeight=True
)[0])

# An interior weighted-handle edit affects the Clip curve and remains Stale.
cmds.undoInfo(openChunk=True, chunkName="MME interior weight signature probe")
cmds.keyTangent(
    plug, edit=True, time=(fixed_time, fixed_time), lock=False, weightLock=False
)
cmds.keyTangent(
    plug,
    edit=True,
    time=(fixed_time, fixed_time),
    outWeight=out_weight + 0.05,
)
cmds.undoInfo(closeChunk=True)
assert rm.preparation_state(reopened, record).state == rm.PREP_STALE
cmds.undo()
assert rm.preparation_state(reopened, record).state == rm.PREP_READY
cmds.keyTangent(
    plug, edit=True, time=(fixed_time, fixed_time), lock=False, weightLock=False
)
cmds.keyTangent(
    plug,
    edit=True,
    time=(fixed_time, fixed_time),
    outAngle=out_angle + 1.0,
)
assert rm.preparation_state(reopened, record).state == rm.PREP_STALE
cmds.keyTangent(
    plug,
    edit=True,
    time=(fixed_time, fixed_time),
    inTangentType="fixed",
    outTangentType="fixed",
    inAngle=in_angle,
    outAngle=out_angle,
    inWeight=in_weight,
    outWeight=out_weight,
    lock=True,
    weightLock=True,
)
assert rm.preparation_state(reopened, record).state == rm.PREP_READY

# Schema-1 scenes stored only the exact hash.  Recreate the production case:
# prepared == extracted, then one current key moves by one ULP.  The strict
# canonical keyed-frame fallback accepts the harmless tail, but rejects either
# a meaningful Guide edit or canonical root corruption and preserves time.
payload = rg.metadata_for(guide)
segment = payload["segments"][record.record_id]
segment.pop("signature_schema", None)
segment["extracted_signature"] = legacy_before
rg._set_metadata(guide, payload)
entries = rm._prepared_entries(root)
legacy_entry = next(value for value in entries if value.get("record_id") == record.record_id)
legacy_entry.pop("guide_signature_schema", None)
legacy_entry["guide_signature"] = legacy_before
rm._set_prepared_entries(root, entries)
value = float(cmds.getAttr(plug, time=start))
cmds.setKeyframe(
    guide,
    attribute="translateX",
    time=start,
    value=math.nextafter(value, math.inf),
)
current_time = float(cmds.currentTime(query=True))
legacy_state = rm.preparation_state(reopened, record)
assert legacy_state.state == rm.PREP_READY
assert float(cmds.currentTime(query=True)) == current_time
cmds.setKeyframe(
    guide,
    attribute="translateX",
    time=start + 1.0,
    value=float(cmds.getAttr(plug, time=start + 1.0)) + 0.01,
)
assert rm.preparation_state(reopened, record).state == rm.PREP_STALE
cmds.undo()
root_value = float(cmds.getAttr(root + ".translateX", time=start))
cmds.setKeyframe(root, attribute="translateX", time=start, value=root_value + 0.01)
assert rm.preparation_state(reopened, record).state == rm.PREP_STALE

print("PREP_SIGNATURE_STABILITY_OK", flush=True)
cmds.quit(force=True)
