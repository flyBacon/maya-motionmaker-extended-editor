"""Non-DAG organization for Extended-owned per-Character infrastructure.

Maya asset containers group nodes in the Outliner without parenting them.  The
canonical ``:root`` must remain a top-level joint for FBX/UE, so a transform
group is intentionally not used here.
"""

from __future__ import annotations

import re

import maya.cmds as cmds

from . import character_export, clip_manager


CONTAINER_MARKER_ATTR = "motionMakerExtendedInfrastructureContainer"
CONTAINER_SCHEMA_ATTR = "motionMakerExtendedInfrastructureContainerSchema"
CONTAINER_CHARACTER_UUID_ATTR = "motionMakerExtendedSourceCharacterUuid"
CONTAINER_CHARACTER_MESSAGE_ATTR = "motionMakerExtendedSourceCharacter"
LEGACY_CONTAINER_MARKER_ATTR = "motionMakerExtendedExportContainer"
LEGACY_CONTAINER_SCHEMA_ATTR = "motionMakerExtendedExportContainerSchema"
CONTAINER_SCHEMA_VERSION = 2


class ExportOrganizationError(character_export.CharacterExportError):
    """Raised when export artifact/container ownership is ambiguous."""


def find_export_container(character_or_identity: str) -> str:
    identity = (
        character_export.character_identity(character_or_identity)
        if cmds.objExists(character_or_identity)
        else str(character_or_identity)
    )
    matches = []
    for node in cmds.ls(type="container", long=True) or []:
        try:
            markers = (
                CONTAINER_MARKER_ATTR,
                LEGACY_CONTAINER_MARKER_ATTR,
            )
            marker = next(
                (
                    attr
                    for attr in markers
                    if cmds.attributeQuery(attr, node=node, exists=True)
                    and cmds.getAttr(f"{node}.{attr}")
                ),
                "",
            )
            if not marker:
                continue
            if cmds.getAttr(f"{node}.{CONTAINER_CHARACTER_UUID_ATTR}") == identity:
                matches.append(node)
        except Exception:
            continue
    if len(matches) > 1:
        raise ExportOrganizationError(
            "Multiple Extended export containers own one Character: "
            + ", ".join(matches)
        )
    return _migrate_container(matches[0]) if matches else ""


def ensure_export_container(
    character: str,
    canonical_root: str = "",
    reference_group: str = "",
) -> str:
    """Create/update one rename-safe Maya asset container for a Character.

    Container membership never changes DAG ancestry.  Only verified
    Extended-owned roots/reference groups are accepted, and nodes already held
    by an unrelated user container are never stolen.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    identity = character_export.character_identity(character)
    container = find_export_container(identity)
    if not container:
        base = _safe_name(character.split("|")[-1].split(":")[-1])
        container = cmds.container(name=f"MME_{base}_Extended")
        cmds.addAttr(container, longName=CONTAINER_MARKER_ATTR, attributeType="bool")
        cmds.setAttr(f"{container}.{CONTAINER_MARKER_ATTR}", True)
        cmds.addAttr(container, longName=CONTAINER_SCHEMA_ATTR, attributeType="long")
        cmds.setAttr(
            f"{container}.{CONTAINER_SCHEMA_ATTR}", CONTAINER_SCHEMA_VERSION
        )
        cmds.addAttr(
            container, longName=CONTAINER_CHARACTER_UUID_ATTR, dataType="string"
        )
        cmds.setAttr(
            f"{container}.{CONTAINER_CHARACTER_UUID_ATTR}", identity, type="string"
        )
        cmds.addAttr(
            container,
            longName=CONTAINER_CHARACTER_MESSAGE_ATTR,
            attributeType="message",
        )
        try:
            cmds.connectAttr(
                character + ".message",
                container + "." + CONTAINER_CHARACTER_MESSAGE_ATTR,
                force=True,
            )
        except Exception:
            pass

    for artifact in (canonical_root, reference_group):
        if not artifact:
            continue
        artifact = (cmds.ls(artifact, long=True) or [artifact])[0]
        if not cmds.objExists(artifact):
            continue
        _validate_owned_artifact(artifact, identity)
        current = cmds.container(query=True, findContainer=artifact) or ""
        if current and current != container:
            raise ExportOrganizationError(
                f"Refusing to remove Extended artifact from another container: "
                f"{artifact} in {current}"
            )
        if current != container:
            cmds.container(
                container,
                edit=True,
                addNode=artifact,
                includeHierarchyBelow=True,
            )
    return container


def find_extended_container(character_or_identity: str) -> str:
    """Preferred v0.15.1 name; the old API remains a compatibility alias."""

    return find_export_container(character_or_identity)


def ensure_extended_container(
    character: str,
    canonical_root: str = "",
    reference_group: str = "",
) -> str:
    return ensure_export_container(character, canonical_root, reference_group)


def organize_motion_trail(character: str, setup) -> str:
    """Add one strictly marker-owned native trail graph without DAG parenting."""

    from . import motion_trails, root_guide

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    identity = character_export.character_identity(character)
    node = getattr(setup, "node", "")
    handle = getattr(setup, "handle", "")
    if not node or not cmds.objExists(node):
        raise ExportOrganizationError("Motion Trail computation node is missing.")
    if cmds.attributeQuery(motion_trails.MARKER_ATTR, node=node, exists=True):
        owners = cmds.listConnections(
            f"{node}.{motion_trails.OWNER_ATTR}", source=True, destination=False
        ) or []
        if len(owners) != 1 or not motion_trails._is_extended_owned_by(node, owners[0]):
            raise ExportOrganizationError("Path Trail ownership is invalid.")
        owner_character = _character_for_path(owners[0])
    elif cmds.attributeQuery(motion_trails.ROOT_MARKER_ATTR, node=node, exists=True):
        owners = cmds.listConnections(
            f"{node}.{motion_trails.ROOT_OWNER_ATTR}", source=True, destination=False
        ) or []
        if len(owners) != 1 or not motion_trails._is_root_trail_node(node):
            raise ExportOrganizationError("Root Trail ownership is invalid.")
        owner_character = root_guide.character_for_guide(owners[0])
    else:
        raise ExportOrganizationError("Refusing to organize an unmanaged Motion Trail.")
    if character_export.character_identity(owner_character) != identity:
        raise ExportOrganizationError("Motion Trail belongs to another Character.")

    container = ensure_export_container(character)
    for artifact, include_hierarchy in ((node, False), (handle, True)):
        if not artifact or not cmds.objExists(artifact):
            continue
        current = cmds.container(query=True, findContainer=artifact) or ""
        if current and current != container:
            raise ExportOrganizationError(
                f"Refusing to move Motion Trail node from another container: {artifact}"
            )
        if current != container:
            cmds.container(
                container,
                edit=True,
                addNode=artifact,
                includeHierarchyBelow=include_hierarchy,
            )
    return container


def container_nodes(container: str) -> tuple[str, ...]:
    if not container or not cmds.objExists(container):
        return ()
    nodes = cmds.container(container, query=True, nodeList=True) or []
    return tuple(sorted((cmds.ls(node, long=True) or [node])[0] for node in nodes))


def _validate_owned_artifact(node: str, identity: str):
    from . import reference_mesh, root_motion

    if cmds.nodeType(node) == "joint" and cmds.attributeQuery(
        root_motion.EXPORT_MARKER_ATTR, node=node, exists=True
    ):
        owner = cmds.getAttr(f"{node}.{root_motion.EXPORT_CHARACTER_UUID_ATTR}") or ""
        if cmds.getAttr(f"{node}.{root_motion.EXPORT_MARKER_ATTR}") and owner == identity:
            return
    if cmds.nodeType(node) == "transform" and cmds.attributeQuery(
        reference_mesh.REFERENCE_GROUP_MARKER_ATTR, node=node, exists=True
    ):
        owner = cmds.getAttr(f"{node}.{reference_mesh.REFERENCE_CHARACTER_UUID_ATTR}") or ""
        if cmds.getAttr(f"{node}.{reference_mesh.REFERENCE_GROUP_MARKER_ATTR}") and owner == identity:
            return
    raise ExportOrganizationError(
        f"Refusing to organize an unmanaged or mismatched export artifact: {node}"
    )


def _safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(value)).strip("_") or "Character"
    return ("Character_" + value if value[0].isdigit() else value)[:64]


def _migrate_container(container: str) -> str:
    """Upgrade and rename only a marker-confirmed legacy asset container."""

    if not cmds.attributeQuery(CONTAINER_MARKER_ATTR, node=container, exists=True):
        cmds.addAttr(container, longName=CONTAINER_MARKER_ATTR, attributeType="bool")
    cmds.setAttr(f"{container}.{CONTAINER_MARKER_ATTR}", True)
    if not cmds.attributeQuery(CONTAINER_SCHEMA_ATTR, node=container, exists=True):
        cmds.addAttr(container, longName=CONTAINER_SCHEMA_ATTR, attributeType="long")
    cmds.setAttr(f"{container}.{CONTAINER_SCHEMA_ATTR}", CONTAINER_SCHEMA_VERSION)
    short = container.rsplit("|", 1)[-1]
    if short.endswith("_Export"):
        container = cmds.rename(container, short[:-7] + "_Extended")
    return (cmds.ls(container, long=True) or [container])[0]


def _character_for_path(path: str) -> str:
    target_uuid = (cmds.ls(path, uuid=True) or [""])[0]
    for generator in clip_manager.generator_nodes():
        current = clip_manager.path_for_generator(generator)
        if current and (cmds.ls(current, uuid=True) or [""])[0] == target_uuid:
            return clip_manager.character_for_generator(generator)
    raise ExportOrganizationError("Could not resolve Path Trail owning Character.")
