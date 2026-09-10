"""Crash-orphaned shadow rigs are cleaned without touching committed/user data."""

import os
import sys
import tempfile

import maya.standalone

maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager, root_motion

cmds.loadPlugin("motionMaker", quiet=True)
cmds.file(new=True, force=True)
character = cmds.motionMaker(
    addCharacter="adsk_canine", namespace="temp_recovery", characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle="basic_wolf")[0]
visualization = cmds.motionMaker(generator, avs=True)[0]
for frame in (1, 2):
    for channel, value in (
        ("translateX", float(frame)),
        ("translateY", 0.0),
        ("translateZ", float(frame) * 2.0),
        ("rotateY", float(frame) * 5.0),
    ):
        cmds.setKeyframe(visualization, attribute=channel, time=frame, value=value)

manager = clip_manager.ClipManager()
record = manager.add("Recovery", generator, action, 1, 2)
prepared = root_motion.prepare_clip(manager, record)
canonical_uuid = cmds.ls(prepared.export_root, uuid=True)[0]
assert root_motion.preparation_state(manager, record).state == root_motion.PREP_READY

# Simulate a process crash after a marker-owned shadow root and namespace exist.
temp_root = root_motion._create_export_root_node(
    character,
    "CrashBuild",
    prepared.pivot,
    record_id=record.record_id,
)
temp_uuid = cmds.ls(temp_root, uuid=True)[0]
temp_namespace = cmds.getAttr(temp_root + "." + root_motion.EXPORT_NAMESPACE_ATTR)
temp_child = cmds.createNode("joint", name=temp_namespace + ":partialJoint", parent=temp_root)
cmds.setKeyframe(temp_child, attribute="translateX", time=1, value=9.0)

# A user node whose name resembles a temp artifact has no ownership marker.
unmanaged = cmds.createNode("transform", name="MMEExport_TMP_user_node")
unmanaged_uuid = cmds.ls(unmanaged, uuid=True)[0]

with tempfile.TemporaryDirectory(prefix="mme_temp_recovery_") as directory:
    scene = os.path.join(directory, "recovered.ma")
    cmds.file(rename=scene)
    cmds.file(save=True, type="mayaAscii", force=True)
    cmds.file(new=True, force=True)
    cmds.file(scene, open=True, force=True)

    # Normal queries ignore uncommitted roots even before cleanup, so a crash
    # artifact cannot make every Clip status Invalid.
    assert len(root_motion.find_prepared_roots(record.record_id)) == 1
    loaded = clip_manager.ClipManager()
    assert root_motion.preparation_state(loaded, record.record_id).state == root_motion.PREP_READY

    report = root_motion.recover_orphan_temp_rigs()
    assert len(report.deleted_roots) == 1
    assert not clip_manager.resolve_uuid(temp_uuid)
    assert not cmds.namespace(exists=temp_namespace)
    assert clip_manager.resolve_uuid(canonical_uuid, "joint")
    assert clip_manager.resolve_uuid(unmanaged_uuid, "transform")
    assert root_motion.preparation_state(loaded, record.record_id).state == root_motion.PREP_READY

    # Recovery is idempotent.
    assert not root_motion.recover_orphan_temp_rigs().deleted_roots

print("MOTIONMAKER_EXTENDED_TEMP_RIG_RECOVERY_OK")
