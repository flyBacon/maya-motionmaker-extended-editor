"""Per-Character export discovery and Game Exporter object-set infrastructure."""

from __future__ import annotations

from dataclasses import dataclass
import re

import maya.cmds as cmds

from . import clip_manager


SET_MARKER_ATTR = "motionMakerExtendedCharacterExportSet"
SET_ROLE_ATTR = "motionMakerExtendedExportSetRole"
SET_CHARACTER_UUID_ATTR = "motionMakerExtendedSourceCharacterUuid"
SET_CHARACTER_MESSAGE_ATTR = "motionMakerExtendedSourceCharacter"
MESH_GROUP_MARKER_ATTR = "motionMakerExtendedExportMeshGroup"
MESH_GROUP_NAMESPACE_ATTR = "motionMakerExtendedExportNamespace"
ANIMATION_SET_ROLE = "animation"
SKELETAL_MESH_SET_ROLE = "skeletalMesh"


class CharacterExportError(clip_manager.ClipManagerError):
    """Raised when a production skeleton or export-set ownership is ambiguous."""


@dataclass(frozen=True)
class SkeletonDiscovery:
    character: str
    source_root: str
    generated_joints: tuple[str, ...]
    production_joints: tuple[str, ...]
    skin_influences: tuple[str, ...]
    skinned_meshes: tuple[str, ...]
    skin_clusters: tuple[str, ...]
    mesh_skin_clusters: tuple[tuple[str, str], ...]
    contact_helpers: tuple[str, ...]

    @property
    def extra_production_joints(self) -> tuple[str, ...]:
        generated = set(self.generated_joints)
        return tuple(node for node in self.production_joints if node not in generated)


@dataclass(frozen=True)
class ExportSets:
    animation_set: str
    skeletal_mesh_set: str = ""


@dataclass(frozen=True)
class CharacterResolution:
    """Live Character Resolution state and its active skinned representation."""

    character: str
    attribute: str
    index: int
    label: str
    relevant_mesh_inventory: tuple[str, ...]
    active_meshes: tuple[str, ...]
    active_mesh_skin_clusters: tuple[tuple[str, str], ...]

    @property
    def is_none(self) -> bool:
        return self.label.strip().lower() == "none"

    @property
    def is_bounding_box(self) -> bool:
        return self.label.strip().lower().replace("_", " ") == "bounding box"


def discover_character_skeleton(character: str) -> SkeletonDiscovery:
    """Discover one complete production joint tree and relevant skinned meshes.

    MotionMaker's generated list establishes the skeleton root.  Every joint
    descendant below that root is retained, including unanimated intermediate
    and terminal joints.  SkinCluster influences are independent authoritative
    evidence: every influence used by a cluster that overlaps this skeleton must
    be contained by the same root, otherwise exporting would be ambiguous.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    # This synchronous info query otherwise creates a blank native undo item
    # during table/reference status refresh. Preserve all authoring recording.
    from . import undo_safety
    with undo_safety.suspend_recording():
        generated = _unique_long(cmds.motionMaker(character, info="joint_nodes") or [])
    generated = [node for node in generated if cmds.nodeType(node) == "joint"]
    if not generated:
        raise CharacterExportError(f"Character has no MotionMaker joint list: {character}")

    generated_set = set(generated)
    roots = [
        node
        for node in generated
        if not any(
            parent in generated_set
            for parent in (cmds.listRelatives(node, parent=True, fullPath=True) or [])
        )
    ]
    if len(roots) != 1:
        raise CharacterExportError(
            "MotionMaker generated joints do not establish one skeleton root: "
            + ", ".join(roots)
        )
    source_root = roots[0]
    descendants = cmds.listRelatives(
        source_root, allDescendents=True, fullPath=True, type="joint"
    ) or []
    production_set = {source_root, *(_long(node) for node in descendants)}
    production = _parent_first(source_root, production_set)
    missing_generated = sorted(generated_set.difference(production_set))
    if missing_generated:
        raise CharacterExportError(
            "MotionMaker joint list crosses skeleton roots: " + ", ".join(missing_generated)
        )

    clusters = []
    mesh_skin_clusters = []
    influences = set()
    meshes = set()
    for cluster in cmds.ls(type="skinCluster", long=True) or []:
        cluster_influences = {
            _long(node)
            for node in (cmds.skinCluster(cluster, query=True, influence=True) or [])
            if cmds.objExists(node)
        }
        if not cluster_influences.intersection(production_set):
            continue
        outside = cluster_influences.difference(production_set)
        if outside:
            raise CharacterExportError(
                f"SkinCluster {cluster} mixes the Character skeleton with external influences: "
                + ", ".join(sorted(outside))
            )
        clusters.append(cluster)
        influences.update(cluster_influences)
        for geometry in cmds.skinCluster(cluster, query=True, geometry=True) or []:
            geometry = _long(geometry)
            if cmds.nodeType(geometry) == "mesh":
                parents = cmds.listRelatives(geometry, parent=True, fullPath=True) or []
                if parents:
                    mesh = _long(parents[0])
                    meshes.add(mesh)
                    mesh_skin_clusters.append((mesh, cluster))
            elif cmds.nodeType(geometry) == "transform":
                meshes.add(geometry)
                mesh_skin_clusters.append((geometry, cluster))

    return SkeletonDiscovery(
        character=character,
        source_root=source_root,
        generated_joints=tuple(generated),
        production_joints=tuple(production),
        skin_influences=tuple(sorted(influences)),
        skinned_meshes=tuple(sorted(meshes)),
        skin_clusters=tuple(sorted(clusters)),
        mesh_skin_clusters=tuple(sorted(set(mesh_skin_clusters))),
        contact_helpers=tuple(discover_contact_helpers(source_root)),
    )


def character_identity(character: str) -> str:
    """Return a rename-safe identity unique to a referenced scene instance.

    Multiple references to one asset can preserve the same asset-node UUID.
    Pair it with the reference-node UUID; local Characters keep their ordinary
    Maya UUID unchanged.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    node_uuid = clip_manager.node_uuid(character)
    try:
        if cmds.referenceQuery(character, isNodeReferenced=True):
            reference_node = cmds.referenceQuery(character, referenceNode=True)
            return f"{clip_manager.node_uuid(reference_node)}:{node_uuid}"
    except Exception:
        pass
    return node_uuid


def discover_contact_helpers(source_root: str) -> list[str]:
    """Return ordinary locator transforms parented within the skeleton tree.

    These remain authoring/helper data.  They are deliberately not converted to
    joints and are not included in canonical skeleton topology or export sets.
    """

    source_root = _long(source_root)
    result = []
    for transform in cmds.listRelatives(
        source_root, allDescendents=True, fullPath=True, type="transform"
    ) or []:
        shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
        if any(cmds.nodeType(shape) == "locator" for shape in shapes):
            result.append(_long(transform))
    return sorted(set(result))


def discover_character_resolution(
    character: str,
    discovery: SkeletonDiscovery | None = None,
) -> CharacterResolution:
    """Resolve the current representation from live enum and DAG visibility.

    The shipped canine/biped rigs drive representation-parent visibility from
    ``CharacterResolution`` through ordinary DG utility nodes.  We deliberately
    do not infer High/Low from names: inventory meshes are selected only when
    their complete transform ancestor chain and output shape are visible at the
    current enum evaluation.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    attribute = character + ".CharacterResolution"
    if not cmds.objExists(attribute):
        raise CharacterExportError(
            f"Character has no CharacterResolution attribute: {character}"
        )
    enum_values = cmds.attributeQuery(
        "CharacterResolution", node=character, listEnum=True
    ) or []
    labels = enum_values[0].split(":") if enum_values else []
    index = int(cmds.getAttr(attribute))
    label = labels[index] if 0 <= index < len(labels) else str(index)
    discovery = discovery or discover_character_skeleton(character)
    active_pairs = []
    for mesh, skin in discovery.mesh_skin_clusters:
        if _is_effectively_visible_mesh(mesh):
            active_pairs.append((_long(mesh), skin))
    active_pairs = sorted(set(active_pairs))
    return CharacterResolution(
        character=character,
        attribute=attribute,
        index=index,
        label=label,
        relevant_mesh_inventory=tuple(discovery.skinned_meshes),
        active_meshes=tuple(mesh for mesh, _skin in active_pairs),
        active_mesh_skin_clusters=tuple(active_pairs),
    )


def ensure_animation_export_set(character: str, export_root: str) -> str:
    """Create/update the explicit animation-only Game Exporter objectSet.

    Maya 2027 Game Exporter selects the *members* of an objectSet before its
    selection-only animation export.  Descendant inclusion is preset/path
    dependent and, in real UE round-trips, a root-only set retained root motion
    while omitting child-joint animation.  The robust contract is therefore the
    clean root plus every canonical joint below it, explicitly and only.
    """

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    export_root = clip_manager.require_node(export_root, "joint", "Export root")
    character_uuid = character_identity(character)
    base = _safe_name(character.split("|")[-1].split(":")[-1])
    animation = _ensure_owned_set(
        character, character_uuid, ANIMATION_SET_ROLE, f"MME_{base}_AnimationExportSet"
    )
    canonical_joints = canonical_export_joints(export_root)
    _replace_set_members(animation, [export_root, *canonical_joints])
    return animation


def canonical_export_joints(export_root: str) -> tuple[str, ...]:
    """Return every joint descendant of one clean canonical export root.

    The clean root is deliberately excluded from the returned tuple so callers
    can make its special top-bone role explicit.  DAG ancestry, not names or the
    MotionMaker generated-joint list, defines membership.
    """

    export_root = clip_manager.require_node(export_root, "joint", "Export root")
    descendants = cmds.listRelatives(
        export_root, allDescendents=True, fullPath=True, type="joint"
    ) or []
    return tuple(sorted({_long(node) for node in descendants}))


def ensure_skeletal_mesh_export_set(
    character: str, export_root: str, meshes
) -> str:
    """Create/update the reference-asset set after semantic mesh validation."""

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    export_root = clip_manager.require_node(export_root, "joint", "Export root")
    valid_meshes = [_long(node) for node in meshes if cmds.objExists(node)]
    if not valid_meshes:
        raise CharacterExportError(
            "A SkeletalMeshExportSet requires validated prepared reference meshes."
        )
    character_uuid = character_identity(character)
    base = _safe_name(character.split("|")[-1].split(":")[-1])
    skeletal = _ensure_owned_set(
        character, character_uuid, SKELETAL_MESH_SET_ROLE, f"MME_{base}_SkeletalMeshExportSet"
    )
    _replace_set_members(skeletal, [export_root, *valid_meshes])
    return skeletal


def ensure_export_sets(character: str, export_root: str, meshes=()) -> ExportSets:
    """Compatibility wrapper; Root preparation should call animation-only API.

    Maya 2027 Game Exporter enumerates exactType objectSet and, in Object Set
    mode, selects that set before selection-only FBX export. Animation export
    uses explicit root + canonical-joint membership; reference-mesh export uses
    the clean root + validated skinned mesh transforms because the skinCluster
    supplies its required influence hierarchy.
    """

    animation = ensure_animation_export_set(character, export_root)
    skeletal = (
        ensure_skeletal_mesh_export_set(character, export_root, meshes)
        if tuple(meshes)
        else ""
    )
    return ExportSets(animation_set=animation, skeletal_mesh_set=skeletal)


def create_export_mesh_copies(
    discovery: SkeletonDiscovery,
    joint_map: dict[str, str],
    export_namespace: str,
) -> tuple[str, tuple[str, ...]]:
    """Removed 0.12 compatibility trap.

    The old structural-only copy route lost real weights in Maya/FBX and must
    never be reintroduced into Root preparation. Use
    :func:`reference_mesh.prepare_character` instead.
    """

    raise CharacterExportError(
        "The 0.12 mesh-copy pipeline is disabled. Use Prepare Reference Mesh."
    )


def update_mesh_group_namespace(group: str, export_namespace: str):
    group = _long(group)
    if group and cmds.objExists(group) and cmds.attributeQuery(
        MESH_GROUP_NAMESPACE_ATTR, node=group, exists=True
    ):
        cmds.setAttr(
            f"{group}.{MESH_GROUP_NAMESPACE_ATTR}", export_namespace, type="string"
        )


def delete_export_mesh_group_for_namespace(export_namespace: str):
    for node in cmds.ls(type="transform", long=True) or []:
        try:
            if not cmds.attributeQuery(MESH_GROUP_MARKER_ATTR, node=node, exists=True):
                continue
            if not cmds.getAttr(f"{node}.{MESH_GROUP_MARKER_ATTR}"):
                continue
            if cmds.getAttr(f"{node}.{MESH_GROUP_NAMESPACE_ATTR}") != export_namespace:
                continue
            owned_history = {
                history
                for descendant in (cmds.listRelatives(
                    node, allDescendents=True, fullPath=True, type="transform"
                ) or [])
                for history in (cmds.ls(cmds.listHistory(descendant) or [], type="skinCluster") or [])
                if history.split(":")[0] == export_namespace
            }
            cmds.delete(node)
            for history in owned_history:
                if cmds.objExists(history):
                    cmds.delete(history)
        except Exception:
            continue


def find_export_set(character_or_uuid: str, role: str) -> str:
    character_uuid = (
        character_identity(character_or_uuid)
        if cmds.objExists(character_or_uuid)
        else str(character_or_uuid)
    )
    matches = []
    for node in cmds.ls(exactType="objectSet", long=True) or []:
        try:
            if not cmds.attributeQuery(SET_MARKER_ATTR, node=node, exists=True):
                continue
            if not cmds.getAttr(f"{node}.{SET_MARKER_ATTR}"):
                continue
            if cmds.getAttr(f"{node}.{SET_ROLE_ATTR}") != role:
                continue
            if cmds.getAttr(f"{node}.{SET_CHARACTER_UUID_ATTR}") != character_uuid:
                continue
            matches.append(node)
        except Exception:
            continue
    if len(matches) > 1:
        raise CharacterExportError(
            f"Multiple Extended-owned {role} export sets exist for Character {character_uuid}: "
            + ", ".join(matches)
        )
    return matches[0] if matches else ""


def _ensure_owned_set(character: str, character_uuid: str, role: str, name: str) -> str:
    existing = find_export_set(character_uuid, role)
    if existing:
        return existing
    node = cmds.sets(empty=True, name=name)
    cmds.addAttr(node, longName=SET_MARKER_ATTR, attributeType="bool")
    cmds.setAttr(f"{node}.{SET_MARKER_ATTR}", True)
    cmds.addAttr(node, longName=SET_ROLE_ATTR, dataType="string")
    cmds.setAttr(f"{node}.{SET_ROLE_ATTR}", role, type="string")
    cmds.addAttr(node, longName=SET_CHARACTER_UUID_ATTR, dataType="string")
    cmds.setAttr(f"{node}.{SET_CHARACTER_UUID_ATTR}", character_uuid, type="string")
    cmds.addAttr(node, longName=SET_CHARACTER_MESSAGE_ATTR, attributeType="message")
    try:
        cmds.connectAttr(
            f"{character}.message", f"{node}.{SET_CHARACTER_MESSAGE_ATTR}", force=True
        )
    except Exception:
        # UUID remains authoritative even if a referenced Character disallows a
        # particular connection configuration.
        pass
    return node


def _replace_set_members(node: str, members: list[str]):
    cmds.sets(clear=node)
    unique = list(dict.fromkeys(_long(member) for member in members if member))
    if unique:
        cmds.sets(unique, addElement=node)


def _skin_influence_indices(skin_cluster: str) -> dict[str, int]:
    result = {}
    for index in cmds.getAttr(f"{skin_cluster}.matrix", multiIndices=True) or []:
        nodes = cmds.listConnections(
            f"{skin_cluster}.matrix[{index}]", source=True, destination=False
        ) or []
        if nodes:
            result[_long(nodes[0])] = int(index)
    return result


def _is_effectively_visible_mesh(transform: str) -> bool:
    """Return evaluated DAG visibility, including representation parent groups."""

    transform = _long(transform)
    current = transform
    while current:
        visibility = current + ".visibility"
        if cmds.objExists(visibility) and not bool(cmds.getAttr(visibility)):
            return False
        parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
        current = parents[0] if parents else ""
    shapes = [
        shape
        for shape in (cmds.listRelatives(transform, shapes=True, fullPath=True) or [])
        if cmds.nodeType(shape) == "mesh"
        and not bool(cmds.getAttr(shape + ".intermediateObject"))
    ]
    return any(
        not cmds.objExists(shape + ".visibility")
        or bool(cmds.getAttr(shape + ".visibility"))
        for shape in shapes
    )


def _parent_first(root: str, nodes: set[str]) -> list[str]:
    result = []

    def visit(node):
        if node not in nodes:
            return
        result.append(node)
        children = cmds.listRelatives(node, children=True, fullPath=True, type="joint") or []
        for child in children:
            visit(_long(child))

    visit(root)
    if set(result) != nodes:
        raise CharacterExportError("Complete skeleton contains disconnected joint descendants.")
    return result


def _unique_long(nodes) -> list[str]:
    return list(dict.fromkeys(_long(node) for node in nodes if cmds.objExists(node)))


def _long(node: str) -> str:
    return (cmds.ls(node, long=True) or [str(node)])[0]


def _safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(value)).strip("_") or "Character"
    return ("Character_" + value if value[0].isdigit() else value)[:64]
