"""Character-holistic Guide ranges, migration, and native simplify regression."""

import json
import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import (
    character_export,
    clip_manager,
    generator_management,
    root_guide,
    root_motion,
)


def make_scene(namespace):
    cmds.file(new=True, force=True)
    cmds.currentUnit(time="film")
    character = cmds.motionMaker(
        addCharacter="adsk_canine", namespace=namespace, characterVersion=1
    )[0]
    generator = cmds.motionMaker(character, addGenerator=True)[0]
    cmds.motionMaker(generator, addPathLocator=True)
    action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
    visualization = generator_management.ensure_generator_visualization(generator)[0]
    manager = clip_manager.ClipManager()
    records = (
        manager.add("A", generator, action, 25, 36),
        manager.add("B", generator, action, 85, 96),
        manager.add("C", generator, action, 145, 156),
    )
    return character, generator, action, visualization, manager, records


def samples(record, offset):
    return tuple(
        root_guide.GuideSample(
            float(frame),
            (offset + frame, 0.1 * frame, offset - frame),
            offset + frame * 0.25,
        )
        for frame in range(int(record.start_frame), int(record.end_frame) + 1)
    )


cmds.loadPlugin("motionMaker", quiet=True)
character, generator, action, visualization, manager, records = make_scene(
    "holistic_guide"
)

# Three extracted Clips share one stable, UUID-free visible Guide name.
guide = ""
for index, record in enumerate(records):
    asset = root_guide.create_or_update(
        record,
        manager.resolve(record),
        visualization,
        samples(record, index * 1000.0),
        {"root_policy": "ground", "source_revision": 0},
    )
    guide = asset.node
    assert root_guide.guide_for_record(record) == guide
assert len(root_guide.find_guides()) == 1
assert guide.rsplit("|", 1)[-1] == "MME_canine_RootMotionGuide"
assert all(record.record_id not in guide for record in records)
assert set(root_guide.metadata_for(guide)["segments"]) == {
    record.record_id for record in records
}
for record in records:
    assert root_motion.bake_root_motion(manager, record).validation.passed
assert all(
    root_motion.preparation_state(manager, record).state == root_motion.PREP_READY
    for record in records
)

signatures = {
    record.record_id: root_guide.curve_signature(
        guide, record.start_frame, record.end_frame
    )
    for record in records
}

# Re-extracting B replaces only B; A/C key+tangent signatures remain exact.
root_guide.create_or_update(
    records[1],
    manager.resolve(records[1]),
    visualization,
    samples(records[1], 2500.0),
    {"root_policy": "ground", "source_revision": 0},
    overwrite_modified=True,
)
assert root_guide.curve_signature(
    guide, records[0].start_frame, records[0].end_frame
) == signatures[records[0].record_id]
assert root_guide.curve_signature(
    guide, records[2].start_frame, records[2].end_frame
) == signatures[records[2].record_id]
assert root_motion.preparation_state(manager, records[0]).state == root_motion.PREP_READY
assert root_motion.preparation_state(manager, records[1]).state == root_motion.PREP_STALE
assert root_motion.preparation_state(manager, records[2]).state == root_motion.PREP_READY

# Editing B is range-scoped; A/C remain automatic and current.
cmds.setKeyframe(guide, attribute="translateY", time=90, value=99.0)
assert root_guide.is_artist_modified(guide, records[1])
assert not root_guide.is_artist_modified(guide, records[0])
assert not root_guide.is_artist_modified(guide, records[2])
assert root_motion.bake_root_motion(manager, records[1]).validation.passed
assert root_motion.preparation_state(manager, records[1]).state == root_motion.PREP_READY

# Maya-native simplify targets selected Guide curve keys and explicit range.
curve = (cmds.listConnections(guide + ".translateY", type="animCurve") or [""])[0]
cmds.playbackOptions(selectionVisible=False)
try:
    root_guide.simplify_selected_range(manager, records[1])
except root_guide.RootGuideError:
    pass
else:
    raise AssertionError("Simplify accepted a missing explicit Time Slider range")
cmds.playbackOptions(
    selectionVisible=True, selectionStartTime=80, selectionEndTime=100
)
try:
    root_guide.simplify_selected_range(manager, records[1])
except root_guide.RootGuideError:
    pass
else:
    raise AssertionError("Simplify accepted a range outside the active Clip")
unrelated = cmds.createNode("animCurveTL", name="UnrelatedSimplifyCurve")
cmds.setKeyframe(unrelated, time=90, value=5.0)
cmds.selectKey(unrelated, time=(90, 90), replace=True)
cmds.playbackOptions(
    selectionVisible=True, selectionStartTime=86, selectionEndTime=94
)
try:
    root_guide.simplify_selected_range(manager, records[1])
except root_guide.RootGuideError:
    pass
else:
    raise AssertionError("Simplify accepted an unrelated animCurve")
assert cmds.keyframe(unrelated, query=True, valueChange=True) == [5.0]
cmds.selectKey(curve, time=(86, 94), replace=True)
cmds.playbackOptions(
    selectionVisible=True, selectionStartTime=86, selectionEndTime=94
)
outside_before = {
    record.record_id: root_guide.curve_signature(
        guide, record.start_frame, record.end_frame
    )
    for record in (records[0], records[2])
}
count_before = cmds.keyframe(curve, query=True, time=(86, 94), keyframeCount=True)
result = root_guide.simplify_selected_range(manager, records[1])
count_after = cmds.keyframe(curve, query=True, time=(86, 94), keyframeCount=True)
assert result.curves == (curve,)
assert count_after <= count_before
assert root_motion.preparation_state(manager, records[1]).state == root_motion.PREP_STALE
assert root_motion.preparation_state(manager, records[0]).state == root_motion.PREP_READY
assert root_motion.preparation_state(manager, records[2]).state == root_motion.PREP_READY
for record in (records[0], records[2]):
    assert root_guide.curve_signature(
        guide, record.start_frame, record.end_frame
    ) == outside_before[record.record_id]
cmds.undo()
assert cmds.keyframe(curve, query=True, time=(86, 94), keyframeCount=True) == count_before
assert root_motion.preparation_state(manager, records[1]).state == root_motion.PREP_READY

# Save/reopen retains the one node and every per-Clip segment.
guide_uuid = cmds.ls(guide, uuid=True)[0]
with tempfile.TemporaryDirectory(prefix="mme_holistic_guide_") as directory:
    scene = os.path.join(directory, "guide.ma")
    cmds.file(rename=scene)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene, open=True, force=True)
    reopened = clip_manager.ClipManager()
    reopened_guides = {
        root_guide.guide_for_record(reopened.get(record.record_id))
        for record in records
    }
    assert len(reopened_guides) == 1
    assert cmds.ls(next(iter(reopened_guides)), uuid=True)[0] == guide_uuid

# Strict schema-1 migration merges marked Guides, preserves fixed tangents, and
# leaves an unmanaged look-alike untouched.
character, generator, action, visualization, manager, records = make_scene(
    "legacy_guide"
)
identity = character_export.character_identity(character)
legacy_nodes = []
before_payloads = {}
for index, record in enumerate(records[:2]):
    node = cmds.spaceLocator(name=f"MME_{record.name}_{record.record_id[:8]}_RootMotionGuide")[0]
    for attr, kind, value in (
        (root_guide.GUIDE_MARKER_ATTR, "bool", True),
        (root_guide.GUIDE_SCHEMA_ATTR, "long", 1),
    ):
        cmds.addAttr(node, longName=attr, attributeType=kind)
        cmds.setAttr(f"{node}.{attr}", value)
    for attr, value in (
        (root_guide.GUIDE_RECORD_ATTR, record.record_id),
        (root_guide.GUIDE_CHARACTER_ID_ATTR, identity),
        (
            root_guide.GUIDE_METADATA_ATTR,
            json.dumps(
                {
                    "guide_schema": 1,
                    "record_id": record.record_id,
                    "character_identity": identity,
                    "generator_uuid": clip_manager.node_uuid(generator),
                    "action_style_uuid": clip_manager.node_uuid(action),
                    "visualization_uuid": clip_manager.node_uuid(visualization),
                    "start": record.start_frame,
                    "end": record.end_frame,
                    "root_policy": "ground",
                    "source_revision": 0,
                    "stale": False,
                }
            ),
        ),
    ):
        cmds.addAttr(node, longName=attr, dataType="string")
        cmds.setAttr(f"{node}.{attr}", value, type="string")
    cmds.addAttr(node, longName=root_guide.GUIDE_CHARACTER_MESSAGE_ATTR, attributeType="message")
    cmds.connectAttr(character + ".message", node + "." + root_guide.GUIDE_CHARACTER_MESSAGE_ATTR)
    for sample in samples(record, index * 500.0):
        for channel, value in zip(
            root_guide.GUIDE_CHANNELS, (*sample.translate, sample.yaw_degrees)
        ):
            cmds.setKeyframe(node, attribute=channel, time=sample.time, value=value)
    cmds.keyTangent(
        node + ".translateY",
        edit=True,
        time=(record.start_frame, record.end_frame),
        inTangentType="fixed",
        outTangentType="fixed",
        inAngle=12.0 + index,
        outAngle=-8.0 - index,
    )
    payload = json.loads(cmds.getAttr(node + "." + root_guide.GUIDE_METADATA_ATTR))
    payload["extracted_signature"] = root_guide.curve_signature(
        node, record.start_frame, record.end_frame
    )
    cmds.setAttr(
        node + "." + root_guide.GUIDE_METADATA_ATTR,
        json.dumps(payload),
        type="string",
    )
    before_payloads[record.record_id] = root_guide.curve_signature(
        node, record.start_frame, record.end_frame
    )
    legacy_nodes.append(node)

unmanaged = cmds.spaceLocator(name="MME_Unmanaged_RootMotionGuide")[0]
migrated = root_guide.guide_for_record(records[0], required=True)
assert len(root_guide.find_guides()) == 1
assert cmds.objExists(unmanaged)
assert migrated.rsplit("|", 1)[-1] == "MME_canine_RootMotionGuide"
for record in records[:2]:
    assert root_guide.curve_signature(
        migrated, record.start_frame, record.end_frame
    ) == before_payloads[record.record_id]
assert root_guide.guide_for_record(records[1]) == migrated  # idempotent

print("MOTIONMAKER_EXTENDED_HOLISTIC_ROOT_GUIDE_OK")
