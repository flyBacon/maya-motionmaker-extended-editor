"""Independent per-Character reference skeletal-mesh preparation.

This subsystem never participates in Clip/Root Motion transactions.  It selects
only the current live Character Resolution, snapshots its bind input geometry,
and explicitly transfers every vertex weight to the stable canonical joints.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re
import uuid

import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma
import maya.cmds as cmds

from . import character_export, clip_manager, export_organization, root_motion


REFERENCE_GROUP_MARKER_ATTR = "motionMakerExtendedReferenceMeshGroup"
REFERENCE_SCHEMA_ATTR = "motionMakerExtendedReferenceMeshSchema"
REFERENCE_CHARACTER_UUID_ATTR = "motionMakerExtendedSourceCharacterUuid"
REFERENCE_CHARACTER_MESSAGE_ATTR = "motionMakerExtendedSourceCharacter"
REFERENCE_NAMESPACE_ATTR = "motionMakerExtendedReferenceNamespace"
REFERENCE_RESOLUTION_INDEX_ATTR = "motionMakerExtendedResolutionIndex"
REFERENCE_RESOLUTION_LABEL_ATTR = "motionMakerExtendedResolutionLabel"
REFERENCE_SOURCE_MESHES_ATTR = "motionMakerExtendedSourceMeshUuidsJson"
REFERENCE_MESH_SOURCE_UUID_ATTR = "motionMakerExtendedSourceMeshUuid"
REFERENCE_SCHEMA_VERSION = 2
WEIGHT_TOLERANCE = 1.0e-8
NORMALIZATION_TOLERANCE = 1.0e-6
DEFORMATION_TOLERANCE = 1.0e-5
REFERENCE_MATRIX_TOLERANCE = 5.0e-5


class ReferenceMeshError(character_export.CharacterExportError):
    """A predictable active-resolution, skin transfer, or ownership failure."""


@dataclass(frozen=True)
class SkinWeightMetrics:
    mesh_count: int
    vertex_count: int
    influence_count: int
    nonzero_weight_count: int
    max_absolute_weight_error: float
    max_vertex_weight_error_sum: float
    max_normalization_error: float
    deformation_joint_count: int
    max_test_vertex_displacement: float

    @property
    def passed(self) -> bool:
        return (
            self.mesh_count > 0
            and self.vertex_count > 0
            and self.nonzero_weight_count > 0
            and self.max_absolute_weight_error <= WEIGHT_TOLERANCE
            and self.max_vertex_weight_error_sum <= WEIGHT_TOLERANCE
            and self.max_normalization_error <= NORMALIZATION_TOLERANCE
            and self.deformation_joint_count > 0
            and self.max_test_vertex_displacement > DEFORMATION_TOLERANCE
        )


@dataclass(frozen=True)
class ReferenceMeshStatus:
    character: str
    group: str
    prepared_resolution: str
    current_resolution: str
    stale: bool


@dataclass(frozen=True)
class ReferenceSpaceMetrics:
    production_joint_count: int
    skin_influence_joint_count: int
    non_influence_joint_count: int
    mesh_count: int
    max_influence_reference_matrix_error: float
    max_non_influence_reference_matrix_error: float
    max_mesh_transform_error: float
    max_bind_pre_matrix_error: float
    max_geom_matrix_error: float

    @property
    def passed(self) -> bool:
        return (
            self.production_joint_count > 0
            and self.mesh_count > 0
            and self.max_influence_reference_matrix_error <= REFERENCE_MATRIX_TOLERANCE
            and self.max_non_influence_reference_matrix_error <= REFERENCE_MATRIX_TOLERANCE
            and self.max_mesh_transform_error <= REFERENCE_MATRIX_TOLERANCE
            and self.max_bind_pre_matrix_error <= REFERENCE_MATRIX_TOLERANCE
            and self.max_geom_matrix_error <= REFERENCE_MATRIX_TOLERANCE
        )


@dataclass(frozen=True)
class PreparedReferenceMesh:
    character: str
    resolution_index: int
    resolution_label: str
    source_meshes: tuple[str, ...]
    prepared_meshes: tuple[str, ...]
    reference_group: str
    canonical_root: str
    skeletal_mesh_export_set: str
    validation: SkinWeightMetrics
    reference_validation: ReferenceSpaceMetrics
    inventory_mesh_count: int


def prepare_character(character: str) -> PreparedReferenceMesh:
    """Transactionally replace one Character's validated reference mesh asset."""

    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    discovery = character_export.discover_character_skeleton(character)
    resolution = character_export.discover_character_resolution(character, discovery)
    if resolution.is_none:
        raise ReferenceMeshError(
            "Character Resolution is None; choose High or Low before Prepare Reference Mesh."
        )
    if resolution.is_bounding_box:
        raise ReferenceMeshError(
            "Character Resolution is Bounding Box. The shipped representation is a "
            "skinned viewport proxy, not a production reference Skeletal Mesh; choose "
            "High or Low explicitly."
        )
    if not resolution.active_mesh_skin_clusters:
        raise ReferenceMeshError(
            f"Character Resolution {resolution.label!r} has no active skinned meshes."
        )

    rig = root_motion.ensure_character_export_rig(character)
    joint_map = dict(rig.joint_map)
    old_group = find_reference_group(character)
    previous_selection = cmds.ls(selection=True, long=True) or []
    previous_time = float(cmds.currentTime(query=True))
    source_state = _capture_source_state(resolution.active_mesh_skin_clusters)
    new_group = ""
    prepared_meshes: tuple[str, ...] = ()
    namespace = _temporary_namespace(character)
    commit_started = False
    chunk_open = True
    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Prepare Reference Mesh")
    try:
        new_group = _create_reference_group(character, resolution, namespace)
        built = []
        pairs = []
        for source_mesh, source_skin in resolution.active_mesh_skin_clusters:
            prepared, prepared_skin = _build_reference_mesh(
                source_mesh,
                source_skin,
                joint_map,
                rig.pivot,
                namespace,
                new_group,
            )
            built.append(prepared)
            pairs.append((source_mesh, source_skin, prepared, prepared_skin))
        # Creating a skinCluster writes the influences' joint.bindPose from the
        # *currently evaluated* pose.  On an animated canonical rig that made
        # weighted joints frame-dependent while the ten non-influence joints
        # correctly retained their stored reference matrices.  Restore the one
        # authoritative 56-joint reference frame after every skinCluster has
        # been created and before any semantic validation.
        root_motion._set_export_reference_bind_pose(
            rig.export_root, joint_map, rig.pivot
        )
        reference_metrics = validate_reference_space(
            pairs, discovery, joint_map, rig.pivot
        )
        if not reference_metrics.passed:
            raise ReferenceMeshError(
                "Prepared reference mesh split the canonical reference space: "
                f"influence={reference_metrics.max_influence_reference_matrix_error:.6g}, "
                f"nonInfluence={reference_metrics.max_non_influence_reference_matrix_error:.6g}, "
                f"mesh={reference_metrics.max_mesh_transform_error:.6g}, "
                f"bindPre={reference_metrics.max_bind_pre_matrix_error:.6g}, "
                f"geom={reference_metrics.max_geom_matrix_error:.6g}."
            )
        metrics = validate_skin_transfer(pairs, joint_map, discovery.source_root)
        if not metrics.passed:
            raise ReferenceMeshError(
                "Prepared reference mesh failed semantic skin validation: "
                f"weight={metrics.max_absolute_weight_error:.6g}, "
                f"vertexSum={metrics.max_vertex_weight_error_sum:.6g}, "
                f"normalization={metrics.max_normalization_error:.6g}, "
                f"deformationJoints={metrics.deformation_joint_count}, "
                f"maxDisplacement={metrics.max_test_vertex_displacement:.6g}."
            )
        _validate_source_untouched(source_state)

        group_uuid = clip_manager.node_uuid(new_group)
        mesh_uuids = [clip_manager.node_uuid(node) for node in built]
        commit_started = True
        _remove_committed_reference_asset(character, old_group)
        new_group = _commit_reference_group(new_group, character)
        resolved_group = clip_manager.resolve_uuid(group_uuid, "transform")
        if not resolved_group:
            raise ReferenceMeshError("Reference mesh group was lost during commit.")
        new_group = resolved_group
        prepared_meshes = tuple(
            clip_manager.resolve_uuid(node_uuid, "transform") for node_uuid in mesh_uuids
        )
        if any(not node for node in prepared_meshes):
            raise ReferenceMeshError("Prepared reference mesh was lost during commit.")
        root_motion.ensure_export_joint_visibility(rig.export_root)
        _delete_legacy_012_mesh_group(rig.export_root)
        skeletal_set = character_export.ensure_skeletal_mesh_export_set(
            character, rig.export_root, prepared_meshes
        )
        export_organization.ensure_export_container(
            character,
            canonical_root=rig.export_root,
            reference_group=new_group,
        )
        _validate_source_untouched(source_state)
    except Exception:
        if not commit_started and new_group and cmds.objExists(new_group):
            _delete_reference_group(new_group)
        if commit_started:
            cmds.undoInfo(closeChunk=True)
            chunk_open = False
            cmds.undo()
        raise
    finally:
        try:
            cmds.currentTime(previous_time, edit=True)
        except Exception:
            pass
        try:
            existing = [node for node in previous_selection if cmds.objExists(node)]
            cmds.select(existing, replace=True) if existing else cmds.select(clear=True)
        except Exception:
            pass
        if chunk_open:
            cmds.undoInfo(closeChunk=True)

    return PreparedReferenceMesh(
        character=character,
        resolution_index=resolution.index,
        resolution_label=resolution.label,
        source_meshes=resolution.active_meshes,
        prepared_meshes=prepared_meshes,
        reference_group=new_group,
        canonical_root=rig.export_root,
        skeletal_mesh_export_set=skeletal_set,
        validation=metrics,
        reference_validation=reference_metrics,
        inventory_mesh_count=len(resolution.relevant_mesh_inventory),
    )


def reference_mesh_status(character: str) -> ReferenceMeshStatus:
    character = clip_manager.require_node(
        character, clip_manager.CHARACTER_NODE_TYPE, "Character"
    )
    group = find_reference_group(character)
    current = character_export.discover_character_resolution(character)
    prepared = ""
    stale = False
    if group:
        prepared = cmds.getAttr(f"{group}.{REFERENCE_RESOLUTION_LABEL_ATTR}") or ""
        source_uuids = _json_attr(group, REFERENCE_SOURCE_MESHES_ATTR)
        current_uuids = sorted(clip_manager.node_uuid(node) for node in current.active_meshes)
        schema = (
            int(cmds.getAttr(f"{group}.{REFERENCE_SCHEMA_ATTR}"))
            if cmds.attributeQuery(REFERENCE_SCHEMA_ATTR, node=group, exists=True)
            else 0
        )
        stale = (
            schema != REFERENCE_SCHEMA_VERSION
            or int(cmds.getAttr(f"{group}.{REFERENCE_RESOLUTION_INDEX_ATTR}")) != current.index
            or prepared != current.label
            or source_uuids != current_uuids
        )
    return ReferenceMeshStatus(
        character=character,
        group=group,
        prepared_resolution=prepared,
        current_resolution=current.label,
        stale=stale,
    )


def find_reference_group(character_or_identity: str) -> str:
    identity = (
        character_export.character_identity(character_or_identity)
        if cmds.objExists(character_or_identity)
        else str(character_or_identity)
    )
    matches = []
    for node in cmds.ls(type="transform", long=True) or []:
        try:
            if not cmds.attributeQuery(REFERENCE_GROUP_MARKER_ATTR, node=node, exists=True):
                continue
            if not cmds.getAttr(f"{node}.{REFERENCE_GROUP_MARKER_ATTR}"):
                continue
            if cmds.getAttr(f"{node}.{REFERENCE_CHARACTER_UUID_ATTR}") == identity:
                matches.append(node)
        except Exception:
            continue
    if len(matches) > 1:
        raise ReferenceMeshError(
            "Multiple committed reference mesh groups exist for one Character: "
            + ", ".join(matches)
        )
    return matches[0] if matches else ""


def validate_skin_transfer(pairs, joint_map, source_root) -> SkinWeightMetrics:
    """Compare every vertex/influence and exercise non-root deformation."""

    mesh_count = vertex_count = influence_count = nonzero_count = 0
    max_weight_error = max_vertex_error = max_normalization = 0.0
    deformation_joints = 0
    max_displacement = 0.0
    deformation_candidates = {}
    for source_mesh, source_skin, prepared_mesh, prepared_skin in pairs:
        source = _skin_weight_data(source_skin, source_mesh)
        prepared = _skin_weight_data(prepared_skin, prepared_mesh)
        source_index = {node: index for index, node in enumerate(source["influences"])}
        prepared_index = {node: index for index, node in enumerate(prepared["influences"])}
        expected = [joint_map[node] for node in source["influences"]]
        if set(expected) != set(prepared["influences"]):
            raise ReferenceMeshError(
                f"Influence identity mismatch for prepared mesh {prepared_mesh}."
            )
        if source["vertices"] != prepared["vertices"]:
            raise ReferenceMeshError(f"Vertex count changed for {source_mesh}.")
        mesh_count += 1
        vertex_count += source["vertices"]
        influence_count += len(source["influences"])
        for vertex in range(source["vertices"]):
            source_sum = 0.0
            prepared_sum = 0.0
            vertex_error = 0.0
            for source_joint, source_physical in source_index.items():
                prepared_joint = joint_map[source_joint]
                prepared_physical = prepared_index[prepared_joint]
                a = source["weights"][vertex * source["count"] + source_physical]
                b = prepared["weights"][vertex * prepared["count"] + prepared_physical]
                error = abs(a - b)
                max_weight_error = max(max_weight_error, error)
                vertex_error += error
                source_sum += a
                prepared_sum += b
                if abs(a) > WEIGHT_TOLERANCE:
                    nonzero_count += 1
                    if source_joint != source_root:
                        key = clip_manager.node_uuid(prepared_joint)
                        prior = deformation_candidates.get(key)
                        if prior is None or abs(a) > prior[3]:
                            deformation_candidates[key] = (
                                prepared_mesh, prepared_joint, vertex, abs(a)
                            )
            max_vertex_error = max(max_vertex_error, vertex_error)
            if int(cmds.getAttr(f"{source_skin}.normalizeWeights")) != 0:
                max_normalization = max(
                    max_normalization,
                    abs(source_sum - 1.0),
                    abs(prepared_sum - 1.0),
                )
            else:
                max_normalization = max(max_normalization, abs(source_sum - prepared_sum))

    for mesh, joint, vertex, _weight in sorted(
        deformation_candidates.values(), key=lambda item: item[3], reverse=True
    ):
        displacement = _exercise_joint_deformation(mesh, joint, vertex)
        if displacement > DEFORMATION_TOLERANCE:
            deformation_joints += 1
            max_displacement = max(max_displacement, displacement)
        if deformation_joints >= 5:
            break
    return SkinWeightMetrics(
        mesh_count=mesh_count,
        vertex_count=vertex_count,
        influence_count=influence_count,
        nonzero_weight_count=nonzero_count,
        max_absolute_weight_error=max_weight_error,
        max_vertex_weight_error_sum=max_vertex_error,
        max_normalization_error=max_normalization,
        deformation_joint_count=deformation_joints,
        max_test_vertex_displacement=max_displacement,
    )


def validate_reference_space(pairs, discovery, joint_map, pivot) -> ReferenceSpaceMetrics:
    """Validate one common body-centred frame for all joints and bind data.

    The 0.12.1-0.12.3 implementation could deform correctly inside Maya while
    leaving the centre offset on the mesh DAG transform.  Maya's geomMatrix
    compensated for that split, but FBX/UE reference-pose construction did not.
    This validator therefore treats identity mesh/geom matrices and all 56 joint
    bindPose matrices—not just weighted influences—as a hard contract.
    """

    identity = list(om.MMatrix())
    influence_sources = set(discovery.skin_influences)
    max_influence = max_non_influence = 0.0
    for source, exported in joint_map.items():
        expected = root_motion._reference_matrix(source)
        expected[12] -= float(pivot.gait_centroid_world[0])
        expected[14] -= float(pivot.gait_centroid_world[2])
        actual = root_motion._reference_matrix(exported)
        error = _matrix_error(expected, actual)
        if source in influence_sources:
            max_influence = max(max_influence, error)
        else:
            max_non_influence = max(max_non_influence, error)

    max_mesh = max_bind_pre = max_geom = 0.0
    for _source_mesh, _source_skin, prepared_mesh, prepared_skin in pairs:
        max_mesh = max(max_mesh, _matrix_error(
            cmds.xform(prepared_mesh, query=True, worldSpace=True, matrix=True),
            identity,
        ))
        logical = character_export._skin_influence_indices(prepared_skin)
        for source in _skin_influence_paths(_source_skin):
            destination = joint_map[source]
            index = logical.get(_long(destination))
            if index is None:
                raise ReferenceMeshError(
                    f"Could not resolve prepared bind index for {destination}."
                )
            expected_matrix = root_motion._reference_matrix(source)
            expected_matrix[12] -= float(pivot.gait_centroid_world[0])
            expected_matrix[14] -= float(pivot.gait_centroid_world[2])
            expected_inverse = list(om.MMatrix(expected_matrix).inverse())
            actual_inverse = cmds.getAttr(
                f"{prepared_skin}.bindPreMatrix[{index}]"
            )
            max_bind_pre = max(
                max_bind_pre, _matrix_error(expected_inverse, actual_inverse)
            )
        if cmds.objExists(prepared_skin + ".geomMatrix"):
            max_geom = max(
                max_geom,
                _matrix_error(cmds.getAttr(prepared_skin + ".geomMatrix"), identity),
            )

    return ReferenceSpaceMetrics(
        production_joint_count=len(joint_map),
        skin_influence_joint_count=len(influence_sources),
        non_influence_joint_count=len(joint_map) - len(influence_sources),
        mesh_count=len(pairs),
        max_influence_reference_matrix_error=max_influence,
        max_non_influence_reference_matrix_error=max_non_influence,
        max_mesh_transform_error=max_mesh,
        max_bind_pre_matrix_error=max_bind_pre,
        max_geom_matrix_error=max_geom,
    )


def _build_reference_mesh(source_mesh, source_skin, joint_map, pivot, namespace, parent):
    source_influences = _skin_influence_paths(source_skin)
    missing = [node for node in source_influences if node not in joint_map]
    if missing:
        raise ReferenceMeshError(
            "Canonical skeleton is missing skin influences: " + ", ".join(missing)
        )
    source_plug = cmds.connectionInfo(
        f"{source_skin}.input[0].inputGeometry", sourceFromDestination=True
    )
    if not source_plug:
        raise ReferenceMeshError(f"SkinCluster has no bind input geometry: {source_skin}")
    result = _snapshot_mesh_from_plug(source_plug, source_mesh, namespace)
    result = _long(cmds.parent(result, parent, absolute=True)[0])
    # geomMatrix is the skinCluster's stored bind/reference geometry matrix.
    # A live xform query reads the animated evaluation at currentTime and made
    # the supposedly static reference asset depend on the user's timeline.
    matrix = _source_reference_geometry_matrix(source_skin)
    matrix[12] -= float(pivot.gait_centroid_world[0])
    matrix[14] -= float(pivot.gait_centroid_world[2])
    cmds.xform(result, worldSpace=True, matrix=matrix)
    # 0.12.1 left this non-identity conversion on the skinned mesh transform.
    # Maya's geomMatrix made local deformation look correct, but FBX/UE could
    # fold that node offset into the Skeleton reference pose and split weighted
    # from non-weighted/terminal joints.  Bake the complete conversion into the
    # bind geometry before skinning; every exported mesh node remains identity.
    cmds.makeIdentity(
        result,
        apply=True,
        translate=True,
        rotate=True,
        scale=True,
        normal=0,
        preserveNormals=True,
    )
    _add_string_attr(result, REFERENCE_MESH_SOURCE_UUID_ATTR, clip_manager.node_uuid(source_mesh))

    export_influences = [joint_map[node] for node in source_influences]
    export_skin = cmds.skinCluster(
        export_influences,
        result,
        toSelectedBones=True,
        normalizeWeights=int(cmds.getAttr(f"{source_skin}.normalizeWeights")),
        name=f"{namespace}:{_safe_name(source_skin.split(':')[-1])}",
    )[0]
    _copy_skin_settings(source_skin, export_skin)
    _set_reference_bind_matrices(
        export_skin, source_influences, joint_map, pivot, result
    )
    _transfer_weights_explicit(source_skin, source_mesh, export_skin, result, joint_map)
    return _long(result), export_skin


def _source_reference_geometry_matrix(source_skin):
    """Return the skinCluster's persisted bind geometry matrix.

    Reference Mesh preparation deliberately has no current-frame fallback.  A
    missing/unreadable geomMatrix means the source cannot provide a trustworthy
    reference-space contract and must fail without replacing the last good
    committed asset.
    """

    plug = source_skin + ".geomMatrix"
    if not cmds.objExists(plug):
        raise ReferenceMeshError(
            f"SkinCluster has no stored reference geometry matrix: {source_skin}"
        )
    try:
        value = cmds.getAttr(plug)
        matrix = [float(item) for item in value]
    except Exception as exc:
        raise ReferenceMeshError(
            f"Could not read stored reference geometry matrix on {source_skin}: {exc}"
        ) from exc
    if len(matrix) != 16 or not all(math.isfinite(item) for item in matrix):
        raise ReferenceMeshError(
            f"SkinCluster reference geometry matrix is invalid: {source_skin}"
        )
    return matrix


def _transfer_weights_explicit(source_skin, source_mesh, export_skin, export_mesh, joint_map):
    source = _skin_weight_data(source_skin, source_mesh)
    export_fn, export_dag, component = _skin_context(export_skin, export_mesh)
    export_influences = [_long(path.fullPathName()) for path in export_fn.influenceObjects()]
    export_index = {node: index for index, node in enumerate(export_influences)}
    remapped = [0.0] * (source["vertices"] * len(export_influences))
    for source_physical, source_joint in enumerate(source["influences"]):
        destination = joint_map[source_joint]
        if destination not in export_index:
            raise ReferenceMeshError(f"Destination influence is missing: {destination}")
        destination_physical = export_index[destination]
        for vertex in range(source["vertices"]):
            remapped[vertex * len(export_influences) + destination_physical] = (
                source["weights"][vertex * source["count"] + source_physical]
            )
    export_fn.setWeights(
        export_dag,
        component,
        om.MIntArray(range(len(export_influences))),
        om.MDoubleArray(remapped),
        False,
    )


def _skin_weight_data(skin, mesh):
    fn, dag, component = _skin_context(skin, mesh)
    influences = [_long(path.fullPathName()) for path in fn.influenceObjects()]
    weights, count = fn.getWeights(dag, component)
    vertices = om.MFnMesh(dag).numVertices
    return {
        "influences": influences,
        "weights": [float(value) for value in weights],
        "count": int(count),
        "vertices": int(vertices),
    }


def _skin_context(skin, mesh):
    skin_selection = om.MSelectionList()
    skin_selection.add(skin)
    fn = oma.MFnSkinCluster(skin_selection.getDependNode(0))
    shape = _output_mesh_shape(mesh)
    mesh_selection = om.MSelectionList()
    mesh_selection.add(shape)
    dag = mesh_selection.getDagPath(0)
    vertices = om.MFnMesh(dag).numVertices
    component_fn = om.MFnSingleIndexedComponent()
    component = component_fn.create(om.MFn.kMeshVertComponent)
    component_fn.addElements(range(vertices))
    return fn, dag, component


def _skin_influence_paths(skin):
    selection = om.MSelectionList()
    selection.add(skin)
    fn = oma.MFnSkinCluster(selection.getDependNode(0))
    return [_long(path.fullPathName()) for path in fn.influenceObjects()]


def _set_reference_bind_matrices(export_skin, source_influences, joint_map, pivot, mesh):
    logical = character_export._skin_influence_indices(export_skin)
    for source in source_influences:
        destination = joint_map[source]
        index = logical.get(_long(destination))
        if index is None:
            raise ReferenceMeshError(f"Could not resolve bind index for {destination}.")
        matrix = root_motion._reference_matrix(source)
        matrix[12] -= float(pivot.gait_centroid_world[0])
        matrix[14] -= float(pivot.gait_centroid_world[2])
        inverse = list(om.MMatrix(matrix).inverse())
        cmds.setAttr(
            f"{export_skin}.bindPreMatrix[{index}]", *inverse, type="matrix"
        )
    geometry_matrix = cmds.xform(mesh, query=True, worldSpace=True, matrix=True)
    if cmds.objExists(export_skin + ".geomMatrix"):
        cmds.setAttr(export_skin + ".geomMatrix", *geometry_matrix, type="matrix")


def _copy_skin_settings(source, destination):
    for attr in (
        "normalizeWeights",
        "maxInfluences",
        "maintainMaxInfluences",
        "bindMethod",
        "skinningMethod",
        "useComponents",
        "weightDistribution",
        "deformUserNormals",
    ):
        if not (cmds.attributeQuery(attr, node=source, exists=True) and
                cmds.attributeQuery(attr, node=destination, exists=True)):
            continue
        try:
            cmds.setAttr(f"{destination}.{attr}", cmds.getAttr(f"{source}.{attr}"))
        except Exception:
            pass


def _snapshot_mesh_from_plug(source_plug, source_mesh, namespace):
    temporary = cmds.createNode(
        "transform", name=f"{namespace}:MMEReferenceSnapshot_{uuid.uuid4().hex[:8]}"
    )
    shape = cmds.createNode("mesh", parent=temporary, name=temporary.split("|")[-1] + "Shape")
    cmds.connectAttr(source_plug, shape + ".inMesh", force=True)
    cmds.dgeval(shape + ".outMesh")
    name = f"{namespace}:{_safe_name(source_mesh.split('|')[-1].split(':')[-1])}"
    duplicates = cmds.duplicate(
        temporary,
        returnRootsOnly=True,
        inputConnections=False,
        upstreamNodes=False,
        name=name,
    ) or []
    cmds.delete(temporary)
    if not duplicates:
        raise ReferenceMeshError(f"Could not snapshot bind geometry for {source_mesh}.")
    result = _long(duplicates[0])
    if not _output_mesh_shape(result):
        raise ReferenceMeshError(f"Bind geometry snapshot has no output mesh: {result}")
    return result


def _exercise_joint_deformation(mesh, joint, vertex):
    shape = _output_mesh_shape(mesh)
    selection = om.MSelectionList()
    selection.add(shape)
    dag = selection.getDagPath(0)
    fn = om.MFnMesh(dag)
    before = fn.getPoint(int(vertex), om.MSpace.kWorld)
    plug = joint + ".offsetParentMatrix"
    if not cmds.objExists(plug) or cmds.listConnections(plug, source=True, destination=False):
        return 0.0
    old = cmds.getAttr(plug)
    old = old[0] if isinstance(old, (tuple, list)) and len(old) == 1 else old
    delta = om.MEulerRotation(math.radians(7.0), math.radians(3.0), 0.0).asMatrix()
    try:
        changed = om.MMatrix(old) * delta
        cmds.setAttr(plug, *list(changed), type="matrix")
        cmds.dgdirty(joint)
        after = fn.getPoint(int(vertex), om.MSpace.kWorld)
        return float((after - before).length())
    finally:
        cmds.setAttr(plug, *list(old), type="matrix")
        cmds.dgdirty(joint)


def _capture_source_state(pairs):
    return {
        skin: (
            clip_manager.node_uuid(skin),
            tuple(clip_manager.node_uuid(node) for node in _skin_influence_paths(skin)),
        )
        for _mesh, skin in pairs
    }


def _validate_source_untouched(state):
    for skin, expected in state.items():
        if not cmds.objExists(skin) or clip_manager.node_uuid(skin) != expected[0]:
            raise ReferenceMeshError(f"Source SkinCluster changed or disappeared: {skin}")
        current = tuple(clip_manager.node_uuid(node) for node in _skin_influence_paths(skin))
        if current != expected[1]:
            raise ReferenceMeshError(f"Source SkinCluster influences changed: {skin}")


def _create_reference_group(character, resolution, namespace):
    if not cmds.namespace(exists=namespace):
        cmds.namespace(add=namespace)
    group = _long(cmds.createNode(
        "transform", name=f"{namespace}:MMEReferenceMeshes_BUILD", skipSelect=True
    ))
    _add_bool_attr(group, REFERENCE_GROUP_MARKER_ATTR, True)
    _add_long_attr(group, REFERENCE_SCHEMA_ATTR, REFERENCE_SCHEMA_VERSION)
    _add_string_attr(
        group, REFERENCE_CHARACTER_UUID_ATTR, character_export.character_identity(character)
    )
    _add_string_attr(group, REFERENCE_NAMESPACE_ATTR, namespace)
    _add_long_attr(group, REFERENCE_RESOLUTION_INDEX_ATTR, resolution.index)
    _add_string_attr(group, REFERENCE_RESOLUTION_LABEL_ATTR, resolution.label)
    _add_string_attr(
        group,
        REFERENCE_SOURCE_MESHES_ATTR,
        json.dumps(sorted(clip_manager.node_uuid(node) for node in resolution.active_meshes)),
    )
    cmds.addAttr(group, longName=REFERENCE_CHARACTER_MESSAGE_ATTR, attributeType="message")
    try:
        cmds.connectAttr(
            character + ".message", group + "." + REFERENCE_CHARACTER_MESSAGE_ATTR,
            force=True,
        )
    except Exception:
        pass
    return group


def _commit_reference_group(group, character):
    group_uuid = clip_manager.node_uuid(group)
    identity = character_export.character_identity(character)
    stable = f"MMEReference_{root_motion._identity_token(identity)[:12]}"
    temporary = cmds.getAttr(group + "." + REFERENCE_NAMESPACE_ATTR)
    if cmds.namespace(exists=stable):
        remaining = cmds.namespaceInfo(stable, listOnlyDependencyNodes=True, recurse=True) or []
        if remaining:
            raise ReferenceMeshError(
                f"Stable reference namespace is not empty after replacement: {stable}"
            )
        cmds.namespace(removeNamespace=stable)
    cmds.namespace(rename=[temporary, stable])
    group = clip_manager.resolve_uuid(group_uuid, "transform")
    if not group:
        raise ReferenceMeshError("Reference group was lost during namespace rename.")
    character_name = character.split("|")[-1].split(":")[-1]
    cmds.rename(group, f"MME_{_safe_name(character_name)}_ReferenceMeshes")
    result = clip_manager.resolve_uuid(group_uuid, "transform")
    if not result:
        raise ReferenceMeshError("Could not resolve reference group after rename.")
    cmds.setAttr(result + "." + REFERENCE_NAMESPACE_ATTR, stable, type="string")
    return result


def _remove_committed_reference_asset(character, group):
    if group and cmds.objExists(group):
        _delete_reference_group(group)


def _delete_reference_group(group):
    """Delete only an owned group plus its non-DAG skin history and namespace."""

    if not group or not cmds.objExists(group):
        return
    if not cmds.attributeQuery(REFERENCE_GROUP_MARKER_ATTR, node=group, exists=True):
        raise ReferenceMeshError(f"Refusing to delete an unmanaged mesh group: {group}")
    namespace = cmds.getAttr(group + "." + REFERENCE_NAMESPACE_ATTR) or ""
    histories = {
        history
        for descendant in (cmds.listRelatives(
            group, allDescendents=True, fullPath=True, type="transform"
        ) or [])
        for history in (cmds.ls(cmds.listHistory(descendant) or [], type="skinCluster") or [])
        if not namespace or history.split(":")[0] == namespace
    }
    cmds.delete(group)
    for history in histories:
        if cmds.objExists(history):
            cmds.delete(history)
    _remove_empty_namespace(namespace)


def _delete_legacy_012_mesh_group(canonical_root):
    namespace = cmds.getAttr(canonical_root + "." + root_motion.EXPORT_NAMESPACE_ATTR) or ""
    character_export.delete_export_mesh_group_for_namespace(namespace)


def _temporary_namespace(character):
    token = root_motion._identity_token(character_export.character_identity(character))[:8]
    return f"MMEReference_TMP_{token}_{uuid.uuid4().hex[:8]}"


def _remove_empty_namespace(namespace):
    if namespace and cmds.namespace(exists=namespace):
        remaining = cmds.namespaceInfo(namespace, listOnlyDependencyNodes=True, recurse=True) or []
        if not remaining:
            try:
                cmds.namespace(removeNamespace=namespace)
            except Exception:
                pass


def _output_mesh_shape(transform):
    shapes = [
        shape for shape in (cmds.listRelatives(transform, shapes=True, fullPath=True) or [])
        if cmds.nodeType(shape) == "mesh"
        and not bool(cmds.getAttr(shape + ".intermediateObject"))
    ]
    if len(shapes) != 1:
        raise ReferenceMeshError(
            f"Expected one output mesh shape under {transform}; found {shapes}."
        )
    return shapes[0]


def _json_attr(node, attr):
    try:
        value = json.loads(cmds.getAttr(f"{node}.{attr}") or "[]")
    except Exception:
        return []
    return sorted(str(item) for item in value) if isinstance(value, list) else []


def _add_bool_attr(node, name, value):
    cmds.addAttr(node, longName=name, attributeType="bool")
    cmds.setAttr(f"{node}.{name}", bool(value))


def _add_long_attr(node, name, value):
    cmds.addAttr(node, longName=name, attributeType="long")
    cmds.setAttr(f"{node}.{name}", int(value))


def _add_string_attr(node, name, value):
    cmds.addAttr(node, longName=name, dataType="string")
    cmds.setAttr(f"{node}.{name}", str(value), type="string")


def _long(node):
    return (cmds.ls(node, long=True) or [str(node)])[0]


def _safe_name(value):
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(value)).strip("_") or "Mesh"
    return ("Mesh_" + value if value[0].isdigit() else value)[:64]


def _matrix_error(a, b):
    return max(abs(float(left) - float(right)) for left, right in zip(a, b))
