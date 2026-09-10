"""Disposable Maya standalone test for one-way Game Exporter Clip sync."""

import os
import sys
import tempfile

import maya.standalone


maya.standalone.initialize()

import maya.cmds as cmds
import maya.mel as mel


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, game_exporter


cmds.loadPlugin("motionMaker", quiet=True)
cmds.loadPlugin("gameFbxExporter", quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")

character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="exporter_sync_test", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]

manager = clip_manager.ClipManager()
walk = manager.add("Walk", generator, action, 25, 124)
run = manager.add("Run", generator, action, 173, 272)

# Use a real Game Exporter Animation Clips preset with a pre-existing manual
# entry. The sync service must not rename, remove, or rewrite it.
preset = cmds.createNode("gameFbxExporter", name="manualAnimationPreset", skipSelect=True)
cmds.setAttr(preset + ".exportTypeIndex", 2)
cmds.setAttr(preset + ".presetName", "Manual Animation Preset", type="string")
cmds.setAttr(preset + ".isTheLastOneSelected", True)
model_preset = cmds.createNode(
    "gameFbxExporter", name="manualModelPreset", skipSelect=True
)
cmds.setAttr(model_preset + ".exportTypeIndex", 1)
cmds.setAttr(model_preset + ".presetName", "Manual Model Preset", type="string")
mel.eval(
    'global string $gGameFbxExporterCurrentNode; '
    '$gGameFbxExporterCurrentNode = "manualAnimationPreset";'
)
assert game_exporter._current_game_exporter_node() == "manualAnimationPreset"
cmds.setAttr(preset + ".animClips[0].animClipName", "Hand Authored", type="string")
cmds.setAttr(preset + ".animClips[0].animClipStart", 700)
cmds.setAttr(preset + ".animClips[0].animClipEnd", 800)

cmds.playbackOptions(minTime=900, maxTime=1000)
cmds.currentTime(950)
cmds.select(generator, replace=True)
selection_before = cmds.ls(selection=True, long=True)
action_ranges_before = clip_manager.action_style_time_ranges(action)
generator_enabled_before = cmds.getAttr(generator + ".generatorEnabled")

walk_entry = game_exporter.sync_clip(manager, walk)
assert (walk_entry.name, walk_entry.start, walk_entry.end) == ("Walk", 25.0, 124.0)
assert walk_entry.index == 1
assert game_exporter.sync_status(manager, walk) == "Synced"
assert cmds.getAttr(preset + ".animClips[0].animClipName") == "Hand Authored"
assert cmds.getAttr(preset + ".animClips[0].animClipStart") == 700
assert cmds.getAttr(preset + ".animClips[0].animClipEnd") == 800
assert cmds.playbackOptions(query=True, minTime=True) == 900
assert cmds.playbackOptions(query=True, maxTime=True) == 1000
assert cmds.currentTime(query=True) == 950
assert cmds.ls(selection=True, long=True) == selection_before
assert clip_manager.action_style_time_ranges(action) == action_ranges_before
assert cmds.getAttr(generator + ".generatorEnabled") == generator_enabled_before

# A second sync updates in place and never duplicates. Derived Pre/Post are not
# exported: only the record's output Start/End are stored.
assert len(game_exporter.exporter_clips(preset)) == 2
game_exporter.sync_clip(manager, walk)
assert len(game_exporter.exporter_clips(preset)) == 2
manager.update(walk.record_id, start_frame=26, end_frame=124)
assert game_exporter.sync_status(manager, walk) == "Out of Sync"
game_exporter.sync_clip(manager, walk)
assert len(game_exporter.exporter_clips(preset)) == 2
assert (
    cmds.getAttr(preset + ".animClips[1].animClipStart"),
    cmds.getAttr(preset + ".animClips[1].animClipEnd"),
) == (26.0, 124.0)

# Clip rename resolves through the prior ownership fingerprint and updates the
# same exporter item rather than leaving a stale old-name entry.
manager.update(walk.record_id, name="Walk Fast")
game_exporter.sync_clip(manager, walk)
assert len(game_exporter.exporter_clips(preset)) == 2
assert cmds.getAttr(preset + ".animClips[1].animClipName") == "Walk Fast"

synced, failures = game_exporter.sync_selected(manager)
assert not failures
assert len(synced) == 2
assert [(item.name, item.start, item.end) for item in game_exporter.exporter_clips(preset)] == [
    ("Hand Authored", 700.0, 800.0),
    ("Walk Fast", 26.0, 124.0),
    ("Run", 173.0, 272.0),
]
game_exporter.sync_selected(manager)
assert len(game_exporter.exporter_clips(preset)) == 3

# Checkbox-driven sync is authoritative for Extended-owned rows. Unchecking a
# previously-synced Clip removes only that owned exporter row; rechecking creates
# it again without touching the manual row.
manager.set_export_selected(run, False)
assert game_exporter.sync_status(manager, run) == "Remove on Sync"
selected_synced, selected_failures = game_exporter.sync_selected(manager)
assert not selected_failures
assert [item.name for item in selected_synced] == ["Walk Fast"]
assert game_exporter.sync_status(manager, run) == "Excluded"
assert [(item.name, item.start, item.end) for item in game_exporter.exporter_clips(preset)] == [
    ("Hand Authored", 700.0, 800.0),
    ("Walk Fast", 26.0, 124.0),
]
manager.set_export_selected(run, True)
selected_synced, selected_failures = game_exporter.sync_selected(manager)
assert not selected_failures
assert len(selected_synced) == 2
assert len(game_exporter.exporter_clips(preset)) == 3

# Autodesk's delete implementation compacts values toward index zero. Simulate
# deleting the unrelated first row and prove Extended re-finds both owned rows
# by their exact prior fingerprints rather than trusting stale logical indices.
for destination, source in ((0, 1), (1, 2)):
    source_base = f"{preset}.animClips[{source}]"
    destination_base = f"{preset}.animClips[{destination}]"
    cmds.setAttr(
        destination_base + ".animClipName",
        cmds.getAttr(source_base + ".animClipName") or "",
        type="string",
    )
    for attr in ("animClipStart", "animClipEnd", "exportAnimClip", "animClipId"):
        cmds.setAttr(
            destination_base + "." + attr,
            cmds.getAttr(source_base + "." + attr),
        )
    cmds.setAttr(
        destination_base + ".animClipSrcNode",
        cmds.getAttr(source_base + ".animClipSrcNode") or "",
        type="string",
    )
cmds.removeMultiInstance(preset + ".animClips[2]", b=True)
assert game_exporter.sync_status(manager, walk) == "Synced"
assert game_exporter.sync_status(manager, run) == "Synced"
manager.update(walk.record_id, name="Walk Sprint")
game_exporter.sync_clip(manager, walk)
assert cmds.getAttr(preset + ".animClips[0].animClipName") == "Walk Sprint"
assert manager.exporter_mappings[walk.record_id]["index"] == 0

# An unmanaged same-name entry is never claimed merely by matching its name.
third = manager.add("Manual Collision", generator, action, 321, 420)
cmds.setAttr(preset + ".animClips[2].animClipName", third.name, type="string")
cmds.setAttr(preset + ".animClips[2].animClipStart", 1)
cmds.setAttr(preset + ".animClips[2].animClipEnd", 2)
try:
    game_exporter.sync_clip(manager, third)
except game_exporter.GameExporterError as exc:
    assert "unmanaged" in str(exc)
else:
    raise AssertionError("Unmanaged same-name Game Exporter Clip was overwritten")
assert cmds.getAttr(preset + ".animClips[2].animClipStart") == 1

# Deleting a MoMa Clip leaves its ownership tombstone until the next explicit
# Sync. That Sync removes only the uniquely-owned exporter row and compacts the
# remaining manual row without changing its values.
run_mapping = dict(manager.exporter_mappings[run.record_id])
manager.delete(run.record_id)
assert manager.exporter_mappings[run.record_id] == run_mapping
game_exporter.sync_clip(manager, walk)
assert run.record_id not in manager.exporter_mappings
assert [(item.name, item.start, item.end) for item in game_exporter.exporter_clips(preset)] == [
    ("Walk Sprint", 26.0, 124.0),
    ("Manual Collision", 1.0, 2.0),
]

# Mapping is top-level metadata, not part of ClipRecord, and survives save/open.
payload_before = cmds.getAttr(manager.metadata_node + ".takeRecordsJson")
assert "game_exporter_mappings" in payload_before
assert set(vars(walk)) == {
    "record_id",
    "name",
    "generator_uuid",
    "action_style_uuid",
    "start_frame",
    "end_frame",
}
scene_path = os.path.join(tempfile.mkdtemp(prefix="mme_exporter_test_"), "sync.ma")
cmds.file(rename=scene_path)
cmds.file(save=True, type="mayaAscii", force=True)
cmds.file(new=True, force=True)
cmds.file(scene_path, open=True, force=True)
reloaded = clip_manager.ClipManager()
reloaded_walk = reloaded.get(walk.record_id)
assert game_exporter.sync_status(reloaded, reloaded_walk) == "Synced"
assert reloaded.exporter_mappings[walk.record_id]["preset_uuid"] == cmds.ls(
    "manualAnimationPreset", uuid=True
)[0]

# With no Animation Clips preset in a fresh scene, Sync creates a normal
# gameFbxExporter node initialized from Autodesk's shipped animation preset.
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="exporter_create_test", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
fresh_manager = clip_manager.ClipManager()
fresh = fresh_manager.add("Fresh", generator, action, 25, 124)
assert game_exporter.animation_presets() == []
fresh_entry = game_exporter.sync_clip(fresh_manager, fresh)
assert cmds.nodeType(fresh_entry.preset) == "gameFbxExporter"
assert cmds.getAttr(fresh_entry.preset + ".exportTypeIndex") == 2
assert (fresh_entry.name, fresh_entry.start, fresh_entry.end) == ("Fresh", 25.0, 124.0)

print("MOTIONMAKER_EXTENDED_GAME_EXPORTER_SYNC_OK")
