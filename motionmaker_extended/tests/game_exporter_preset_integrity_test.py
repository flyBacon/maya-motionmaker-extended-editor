"""Clip Sync changes animClips only and diagnoses animation-only corruption."""

import os
import sys

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, game_exporter

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="preset_integrity", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
manager = clip_manager.ClipManager()
record = manager.add("Integrity", generator, action, 10, 20)

# A pristine first Sync initializes both shipped defaults. It never creates the
# proven-dangerous animation-only scene state.
preset = game_exporter.active_animation_preset(create=True)
nodes = cmds.ls(type=game_exporter.EXPORTER_NODE_TYPE, long=True) or []
models = [node for node in nodes if cmds.getAttr(node + ".exportTypeIndex") == 1]
assert len(models) == 1 and preset
model = models[0]
cmds.setAttr(model + ".exportPath", "/tmp/user_model_path", type="string")
cmds.setAttr(model + ".selectionSetName", "UserModelSet", type="string")
cmds.setAttr(model + ".upAxis", 2)
cmds.setAttr(model + ".moveToOrigin", True)


def preset_contract(node):
    result = {}
    for attr in (
        "exportTypeIndex", "isTheLastOneSelected", "isTheLastOneUsed",
        "exportPath", "selectionSetName", "upAxis", "moveToOrigin",
        "skinning", "blendshapes", "inputConnections",
    ):
        if cmds.attributeQuery(attr, node=node, exists=True):
            result[attr] = cmds.getAttr(f"{node}.{attr}")
    return result


model_before = preset_contract(model)
animation_before = preset_contract(preset)
game_exporter.sync_clip(manager, record)
assert preset_contract(model) == model_before
assert preset_contract(preset) == animation_before
assert game_exporter.exporter_clips(preset)[0].name == "Integrity"
report = game_exporter.inspect_scene_presets()
assert not report["issues"], report

# Re-sync updates only the owned compound row, not Model path/set/options or
# last-selected/last-used flags on either preset.
manager.update(record.record_id, start_frame=11, end_frame=21)
model_before = preset_contract(model)
animation_before = preset_contract(preset)
game_exporter.sync_clip(manager, record)
assert preset_contract(model) == model_before
assert preset_contract(preset) == animation_before

# Forensic-only legacy/broken-like state: no automatic Model repair and no
# animClips mutation. The deterministic report explains shipped MEL's failure.
cmds.file(new=True, force=True)
broken_animation = game_exporter._create_preset_from_default(
    "Broken Animation Only", game_exporter.DEFAULT_PRESET_FILE
)
report = game_exporter.inspect_scene_presets()
assert any("No Model preset" in issue for issue in report["issues"])
manager = clip_manager.ClipManager(auto_load=False)
try:
    game_exporter.sync_selected(manager)
except game_exporter.GameExporterError as exc:
    assert "no Model preset" in str(exc)
else:
    raise AssertionError("Animation-only corrupted preset state was modified")
assert cmds.objExists(broken_animation)
assert game_exporter.exporter_clips(broken_animation) == []

print("MOTIONMAKER_EXTENDED_GAME_EXPORTER_PRESET_INTEGRITY_OK")
