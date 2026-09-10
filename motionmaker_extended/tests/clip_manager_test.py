"""Disposable persistence, context, range and identity tests for Clip Manager."""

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

from motionmaker_extended import clip_manager


cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
cmds.playbackOptions(minTime=1, maxTime=600)

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="extended_clip_test", characterVersion=1
)[0]
generator_a = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator_a, addPathLocator=True)
action_a = cmds.motionMaker(generator_a, addActionStyle="basic_wolf")[0]
generator_b = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator_b, addPathLocator=True)
action_b = cmds.motionMaker(generator_b, addActionStyle="basic_wolf")[0]

# Product baseline: a first Clip always reserves from frame 1, even when the
# current Time Slider minimum is negative.
cmds.playbackOptions(minTime=-1, maxTime=600)
empty_manager = clip_manager.ClipManager()
assert empty_manager.next_available_range(generator_a) == (25.0, 124.0)
assert clip_manager.clip_timing(25, 124).reserved_start == 1.0
cmds.playbackOptions(minTime=1, maxTime=600)

# Simulate a real 0.4 scene before creating the 0.5 service. Legacy network and
# attribute names stay intact; schema 1 records load without being rewritten.
legacy_record = {
    "record_id": "legacy-clip-id",
    "name": "Legacy Walk",
    "generator_uuid": clip_manager.node_uuid(generator_a),
    "action_style_uuid": clip_manager.node_uuid(action_a),
    "start_frame": 25.0,
    "end_frame": 124.0,
}
legacy_node = cmds.createNode("network", name=clip_manager.METADATA_NODE_BASENAME)
cmds.addAttr(legacy_node, longName=clip_manager.MARKER_ATTR, attributeType="bool")
cmds.addAttr(legacy_node, longName=clip_manager.SCHEMA_ATTR, attributeType="long")
cmds.addAttr(legacy_node, longName=clip_manager.DATA_ATTR, dataType="string")
cmds.setAttr(f"{legacy_node}.{clip_manager.MARKER_ATTR}", True)
cmds.setAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}", 1)
cmds.setAttr(
    f"{legacy_node}.{clip_manager.DATA_ATTR}",
    json.dumps({"schema": 1, "records": [legacy_record]}),
    type="string",
)

# The exact 0.5-0.7 schema 2 shape also loads without mutation; exporter
# ownership is simply absent until a later explicit sync.
cmds.setAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}", 2)
cmds.setAttr(
    f"{legacy_node}.{clip_manager.DATA_ATTR}",
    json.dumps(
        {
            "schema": 2,
            "context_policy": {
                "kind": "scene_fps_seconds",
                "pre_seconds": 1.0,
                "post_seconds": 1.0,
            },
            "records": [legacy_record],
        }
    ),
    type="string",
)
schema_two_manager = clip_manager.ClipManager()
assert schema_two_manager.loaded_schema == 2
assert [item.name for item in schema_two_manager.records] == ["Legacy Walk"]
assert schema_two_manager.exporter_mappings == {}
assert schema_two_manager.is_export_selected(schema_two_manager.records[0])
assert cmds.getAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}") == 2

# 0.8-0.9 schema 3 added exporter ownership but had no checkbox exclusions.
# Its records must likewise load as selected without mutating the scene.
cmds.setAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}", 3)
cmds.setAttr(
    f"{legacy_node}.{clip_manager.DATA_ATTR}",
    json.dumps(
        {
            "schema": 3,
            "context_policy": {
                "kind": "scene_fps_seconds",
                "pre_seconds": 1.0,
                "post_seconds": 1.0,
            },
            "records": [legacy_record],
            "game_exporter_mappings": {},
        }
    ),
    type="string",
)
schema_three_manager = clip_manager.ClipManager()
assert schema_three_manager.loaded_schema == 3
assert [item.name for item in schema_three_manager.records] == ["Legacy Walk"]
assert schema_three_manager.is_export_selected(schema_three_manager.records[0])
assert cmds.getAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}") == 3

# Restore the 0.4 fixture so the same test also proves schema 1 migration.
cmds.setAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}", 1)
cmds.setAttr(
    f"{legacy_node}.{clip_manager.DATA_ATTR}",
    json.dumps({"schema": 1, "records": [legacy_record]}),
    type="string",
)

manager = clip_manager.ClipManager()
assert manager.loaded_schema == 1
assert [item.name for item in manager.records] == ["Legacy Walk"]
assert cmds.getAttr(f"{legacy_node}.{clip_manager.SCHEMA_ATTR}") == 1

# One second is derived from the current scene time unit, never hard-coded.
for unit, expected in (("film", 24.0), ("ntsc", 30.0), ("ntscf", 60.0)):
    cmds.currentUnit(time=unit)
    assert clip_manager.scene_fps() == expected
    assert clip_manager.context_frames() == expected
    timing = clip_manager.clip_timing(31, 131)
    assert timing.context_frames == expected
    assert timing.reserved_start == 31.0 - expected
    assert timing.reserved_end == 131.0 + expected
    assert (timing.pre_start, timing.pre_end) == (31.0 - expected, 30.0)
    assert (timing.post_start, timing.post_end) == (132.0, 131.0 + expected)
    assert timing.duration_frames == 101.0  # Maya inclusive [Start, End]
    assert timing.duration_seconds == 101.0 / expected
cmds.currentUnit(time="film")

# First-fit packs complete [PRE][OUTPUT][POST] ranges with no arbitrary gap.
# Existing Legacy Walk: output 25-124, reserved 1-148.
assert manager.next_available_range(generator_a) == (173.0, 272.0)
walk_fast = manager.add("Walk Fast", generator_a, action_a, 173, 272)
# Walk Fast reserved 149-296, so a second Generator begins at reserved 297.
turn = manager.add("Turn Left", generator_b, action_b, 321, 400)
assert manager.timing(turn).reserved_start == 297.0
assert manager.timing(turn).reserved_end == 424.0
assert len(manager.records_for_generator(generator_a)) == 2
assert len(manager.records_for_generator(generator_b)) == 1
assert all(manager.is_export_selected(record) for record in manager.records)
assert manager.next_available_range(generator_a) == (449.0, 548.0)
assert manager.next_available_range(generator_a, length=37) == (449.0, 485.0)

# Changing scene FPS widens derived context and can invalidate previously legal
# adjacency; records are never silently moved.
cmds.currentUnit(time="ntsc")
assert manager.status(manager.get("legacy-clip-id")).startswith("Overlap:")
assert manager.status(walk_fast).startswith("Overlap:")
cmds.currentUnit(time="film")

# Output ranges can be disjoint while their context still collides. Collision is
# Character-level even when the proposed Clip uses another Generator.
try:
    manager.add("Context Collision", generator_b, action_b, 125, 148)
except clip_manager.ClipOverlapError as exc:
    assert {item.name for item in exc.conflicts} == {"Legacy Walk", "Walk Fast"}
else:
    raise AssertionError("Cross-Generator reserved-range overlap was accepted")

# Failed edits are atomic.
try:
    manager.update(turn.record_id, start_frame=280, end_frame=360)
except clip_manager.ClipOverlapError:
    pass
else:
    raise AssertionError("Overlapping Clip edit was accepted")
assert (turn.start_frame, turn.end_frame) == (321.0, 400.0)

# Editing Start/End immediately changes derived context; no cached range exists.
timing_before = manager.timing(turn)
manager.update(turn.record_id, start_frame=322, end_frame=401)
timing_after = manager.timing(turn)
assert timing_before.reserved_start == 297.0
assert timing_after.reserved_start == 298.0
assert timing_after.reserved_end == 425.0

# Export selection is top-level Manager state. Records stay unchanged, legacy
# and new Clips default checked, and only unchecked exceptions are persisted.
manager.set_export_selected(walk_fast, False)
assert not manager.is_export_selected(walk_fast)
assert manager.is_export_selected(turn)
assert [record.record_id for record in manager.export_selected_records()] == [
    "legacy-clip-id",
    turn.record_id,
]

# Record identity is the Action Control UUID, not its fragile array index.
legacy = manager.get("legacy-clip-id")
cmds.disconnectAttr(action_a + ".message", generator_a + ".actionStyles[0].actionController")
cmds.connectAttr(
    action_a + ".message", generator_a + ".actionStyles[3].actionController", force=True
)
assert manager.resolve(legacy).action_style_index == 3
assert manager.resolve(walk_fast).action_style_index == 3

# Generate preparation merges only Active Windows connected to the requested
# Clip range, preserving unrelated windows and guaranteeing full coverage.
action_b_interface = clip_manager.action_interface.NodeInterface(action_b)
existing_range_indices = [
    item[0] for item in action_b_interface.getTimeRangeItems() or []
]
if existing_range_indices:
    action_b_interface.removeTimeRanges(existing_range_indices)
action_b_interface.setTimeRange(1, 40, 0)
action_b_interface.setTimeRange(60, 80, 3)
action_b_interface.setTimeRange(200, 240, 7)
assert not clip_manager.action_style_covers_range(action_b, 25, 100)
changed_range = clip_manager.ensure_action_style_covers_range(action_b, 25, 100)
assert changed_range == (0, 1.0, 100.0)
assert clip_manager.action_style_covers_range(action_b, 25, 100)
assert clip_manager.action_style_time_ranges(action_b) == [
    (0, 1.0, 100.0),
    (7, 200.0, 240.0),
]
assert clip_manager.ensure_action_style_covers_range(action_b, 25, 100) is None

# UUID identity survives normal Maya rename; Character remains derived.
generator_b_uuid = turn.generator_uuid
generator_b = cmds.rename(generator_b, "generator_turnLeft")
resolved_turn = manager.resolve(turn)
assert clip_manager.node_uuid(resolved_turn.generator) == generator_b_uuid
assert resolved_turn.character == (cmds.ls(character, long=True) or [character])[0]

# A Generator referenced by any Clip is protected by the Manager service.
try:
    manager.assert_generator_not_referenced(generator_b)
except clip_manager.ClipReferenceError as exc:
    assert [item.name for item in exc.records] == ["Turn Left"]
else:
    raise AssertionError("Referenced Generator was not protected")

# Focus frames full context but leaves current time at output Start.
manager.focus(turn)
assert cmds.playbackOptions(query=True, minTime=True) == 298.0
assert cmds.playbackOptions(query=True, maxTime=True) == 425.0
assert cmds.currentTime(query=True) == 322.0

# Generate supplies the exact output range and must not reframe or move time.
captured = {}


def fake_motion_maker(generator, **kwargs):
    captured["generator"] = generator
    captured.update(kwargs)
    return ["mock-success"]


cmds.playbackOptions(minTime=700, maxTime=900)
cmds.currentTime(777)
assert manager.generate(turn, command=fake_motion_maker) == ["mock-success"]
assert clip_manager.node_uuid(captured["generator"]) == generator_b_uuid
assert captured == {
    "generator": captured["generator"],
    "generate": True,
    "asi": clip_manager.action_style_index(generator_b, action_b),
    "sf": 322.0,
    "ef": 401.0,
}
assert cmds.playbackOptions(query=True, minTime=True) == 700.0
assert cmds.playbackOptions(query=True, maxTime=True) == 900.0
assert cmds.currentTime(query=True) == 777.0

# The next normal save upgrades schema 1 in place. Per-record pre/post values do
# not exist; only the policy is versioned at payload level.
metadata = manager.save()
assert metadata == legacy_node
payload = json.loads(cmds.getAttr(f"{metadata}.{clip_manager.DATA_ATTR}"))
assert payload["schema"] == clip_manager.SCHEMA_VERSION
assert payload["context_policy"] == {
    "kind": "scene_fps_seconds",
    "pre_seconds": 1.0,
    "post_seconds": 1.0,
}
assert payload["game_exporter_excluded_record_ids"] == [walk_fast.record_id]
assert cmds.getAttr(f"{metadata}.{clip_manager.SCHEMA_ATTR}") == clip_manager.SCHEMA_VERSION
for record_data in payload["records"]:
    assert "pre" not in record_data
    assert "post" not in record_data
    assert "reserved" not in record_data

# Metadata survives Maya save/reopen under its legacy node identity.
scene_path = os.path.join(tempfile.mkdtemp(prefix="mme_clip_test_"), "clips.ma")
cmds.file(rename=scene_path)
cmds.file(save=True, type="mayaAscii", force=True)
cmds.file(new=True, force=True)
cmds.file(scene_path, open=True, force=True)

reloaded = clip_manager.ClipManager()
assert [item.name for item in reloaded.records] == [
    "Legacy Walk",
    "Walk Fast",
    "Turn Left",
]
reloaded_turn = reloaded.get(turn.record_id)
assert not reloaded.is_export_selected(reloaded.get(walk_fast.record_id))
assert reloaded.is_export_selected(reloaded_turn)
assert clip_manager.node_uuid(reloaded.resolve(reloaded_turn).generator) == generator_b_uuid

# External/native deletion does not silently delete Clip metadata; the record is
# explicitly invalid until reassigned or deleted in the Manager.
reloaded_generator_b = reloaded.resolve(reloaded_turn).generator
cmds.delete(reloaded_generator_b)
assert reloaded.get(turn.record_id) is reloaded_turn
assert "missing Generator" in reloaded.status(reloaded_turn)

print("MOTIONMAKER_EXTENDED_CLIP_MANAGER_OK")
