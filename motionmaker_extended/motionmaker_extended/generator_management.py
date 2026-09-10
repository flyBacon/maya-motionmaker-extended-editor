"""Safe scene operations for MotionMaker Generator setups.

The Autodesk command owns Generator and Action Control deletion, but it leaves
the connected Path Locator and Visualization transforms behind.  This module
wraps that real Maya behavior without changing Autodesk's installed modules.
"""

from __future__ import annotations

from dataclasses import dataclass

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface

from . import motion_trails, path_authoring


CHARACTER_NODE_TYPE = "momaCharacter"
GENERATOR_NODE_TYPE = "momaGenerator"
ACTION_CONTROL_NODE_TYPE = "momaActionControl"
PATH_SHAPE_NODE_TYPE = "momaPathLocator"
VISUALIZATION_SHAPE_NODE_TYPE = "momaVisualization"


class GeneratorManagementError(RuntimeError):
    """Raised when a requested setup operation would be unsafe or ambiguous."""


@dataclass(frozen=True)
class PreservedNode:
    node: str
    reason: str


@dataclass(frozen=True)
class GeneratorDeletionPlan:
    generator: str
    character: str
    path: str
    action_controls: tuple[str, ...]
    visualization: str
    cleanup_nodes: tuple[str, ...]
    preserved_nodes: tuple[PreservedNode, ...]


def create_generator_setup(
    character: str,
    create_motion_trail: bool = True,
) -> tuple[str, str]:
    """Atomically create Generator + Path + mandatory Visualization.

    The Extended Motion Trail is always maintained; ``create_motion_trail`` is
    retained as a compatibility parameter and now controls initial visibility.
    Visualization is generated-root infrastructure and is never optional.
    """

    character = _require_character(character)
    # Registered MotionMaker Characters are commonly reference-backed while the
    # native command still supports adding local Generator children to them.
    # Let motionMaker validate the Character instead of rejecting references here.

    generator = ""
    path = ""
    visualization = ""
    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Add Generator")
    try:
        created = cmds.motionMaker(character, addGenerator=True) or []
        if not created:
            raise GeneratorManagementError("MotionMaker did not create a Generator.")
        generator = _long_name(created[0])

        created_paths = cmds.motionMaker(generator, addPathLocator=True) or []
        if not created_paths:
            raise GeneratorManagementError(
                f"MotionMaker created {generator}, but did not create its Path Locator."
            )
        path = _long_name(created_paths[0])
        visualization, _created = ensure_generator_visualization(generator)
        path_authoring.configure_created_path(path)
        motion_trails.create_path_motion_trail(path)
        motion_trails.set_extended_motion_trail_visibility(create_motion_trail)
    except Exception:
        # Keep Generator + Path + optional trail atomic. Deleting the Path also
        # removes its native snapshot/motionTrail graph.
        if path and cmds.objExists(path):
            cmds.delete(path)
        if visualization and cmds.objExists(visualization):
            cmds.delete(visualization)
        if generator and cmds.objExists(generator):
            cmds.delete(generator)
        raise
    finally:
        cmds.undoInfo(closeChunk=True)

    return _long_name(generator), _long_name(path)


def ensure_generator_visualization(generator: str) -> tuple[str, bool]:
    """Return one live Visualization, creating it through Autodesk if absent.

    The Generator message connection is the sole ownership truth.  Creating a
    Visualization after an old Generate does *not* synthesize historical keys;
    Root preparation will still require regeneration of the Clip range.
    """

    generator = _require_generator(generator)
    interface = generator_interface.NodeInterface(generator)
    connected = _controller_transform(
        interface.getVisualizationNode(), VISUALIZATION_SHAPE_NODE_TYPE
    )
    if connected:
        if not _has_shape_type(connected, VISUALIZATION_SHAPE_NODE_TYPE):
            raise GeneratorManagementError(
                f"Generator has an invalid Visualization connection: {connected}"
            )
        return connected, False

    created = cmds.motionMaker(generator, avs=True) or []
    connected = _controller_transform(
        interface.getVisualizationNode(), VISUALIZATION_SHAPE_NODE_TYPE
    )
    if not connected and created:
        connected = _controller_transform(created[0], VISUALIZATION_SHAPE_NODE_TYPE)
    if not connected or not _has_shape_type(connected, VISUALIZATION_SHAPE_NODE_TYPE):
        raise GeneratorManagementError(
            f"MotionMaker did not create a valid Visualization for {generator}."
        )
    return connected, True


def generator_visualization(generator: str) -> str:
    """Read the live Generator-owned Visualization without creating one."""

    generator = _require_generator(generator)
    interface = generator_interface.NodeInterface(generator)
    return _controller_transform(
        interface.getVisualizationNode(), VISUALIZATION_SHAPE_NODE_TYPE
    )


def normalize_character_visualizations(character: str) -> tuple[str, ...]:
    """Idempotently ensure mandatory Visualization infrastructure on all Generators."""

    character = _require_character(character)
    created = []
    for generator in _generator_children(character):
        visualization, was_created = ensure_generator_visualization(generator)
        if was_created:
            created.append(visualization)
    return tuple(created)


def plan_generator_deletion(generator: str) -> GeneratorDeletionPlan:
    """Describe exactly what a safe Generator setup deletion will affect."""

    generator = _require_generator(generator)
    character = _character_for_generator(generator)
    generators = _generator_children(character)
    if len(generators) <= 1:
        raise GeneratorManagementError(
            "The last Generator is protected. Create another Generator before deleting this one."
        )
    if _is_read_only(generator):
        raise GeneratorManagementError(f"Generator is referenced or locked: {generator}")

    interface = generator_interface.NodeInterface(generator)
    path = _controller_transform(interface.getPathControl(), PATH_SHAPE_NODE_TYPE)
    visualization = _controller_transform(
        interface.getVisualizationNode(), VISUALIZATION_SHAPE_NODE_TYPE
    )
    actions = tuple(
        _long_name(node)
        for index in (interface.getActionStylesIndices() or [])
        if (node := interface.getActionControlNode(index))
        and cmds.objExists(node)
        and cmds.nodeType(node) == ACTION_CONTROL_NODE_TYPE
    )

    # A Generator's native destructor deletes its Action Controls.  If one was
    # connected to another Generator through custom scripting, proceeding would
    # damage that other setup, so reject rather than trying to outsmart native code.
    for action in actions:
        others = _other_connected_generators(action, generator)
        if others:
            raise GeneratorManagementError(
                "Cannot safely delete this Generator because Action Control "
                f"{action} is also connected to: {', '.join(others)}"
            )

    cleanup: list[str] = list(actions)  # fallback only; native deletion normally removes them
    preserved: list[PreservedNode] = []
    for node, expected_shape, label in (
        (path, PATH_SHAPE_NODE_TYPE, "Path Locator"),
        (visualization, VISUALIZATION_SHAPE_NODE_TYPE, "Visualization"),
    ):
        if not node:
            continue
        if not _has_shape_type(node, expected_shape):
            preserved.append(PreservedNode(node, f"not a {expected_shape} controller"))
        elif _other_connected_generators(node, generator):
            preserved.append(PreservedNode(node, f"shared {label}"))
        elif _is_read_only(node):
            preserved.append(PreservedNode(node, f"referenced or locked {label}"))
        else:
            cleanup.append(node)

    return GeneratorDeletionPlan(
        generator=generator,
        character=character,
        path=path,
        action_controls=actions,
        visualization=visualization,
        cleanup_nodes=tuple(_unique(cleanup)),
        preserved_nodes=tuple(preserved),
    )


def delete_generator_setup(generator_or_plan: str | GeneratorDeletionPlan) -> GeneratorDeletionPlan:
    """Delete a planned setup in one undo chunk and return the applied plan."""

    requested_plan = (
        generator_or_plan
        if isinstance(generator_or_plan, GeneratorDeletionPlan)
        else plan_generator_deletion(generator_or_plan)
    )
    # Recompute ownership immediately before deletion. A modal confirmation makes
    # changes unlikely, but callbacks/scripts can still alter graph connections.
    plan = plan_generator_deletion(requested_plan.generator)
    if isinstance(generator_or_plan, GeneratorDeletionPlan) and plan != requested_plan:
        raise GeneratorManagementError(
            "The Generator setup changed after confirmation; refresh and retry."
        )
    generator = plan.generator

    cmds.undoInfo(openChunk=True, chunkName="MotionMaker Extended Delete Generator")
    try:
        cmds.delete(generator)
        for node in plan.cleanup_nodes:
            if cmds.objExists(node):
                cmds.delete(node)
        if cmds.objExists(generator):
            raise GeneratorManagementError(f"Maya did not delete Generator: {generator}")
    finally:
        cmds.undoInfo(closeChunk=True)
    return plan


def _require_character(node: str) -> str:
    node = _long_name(node)
    if not node or not cmds.objExists(node) or cmds.nodeType(node) != CHARACTER_NODE_TYPE:
        raise GeneratorManagementError(f"Not a MotionMaker Character: {node or '<empty>'}")
    return node


def _require_generator(node: str) -> str:
    node = _long_name(node)
    if not node or not cmds.objExists(node) or cmds.nodeType(node) != GENERATOR_NODE_TYPE:
        raise GeneratorManagementError(f"Not a MotionMaker Generator: {node or '<empty>'}")
    return node


def _character_for_generator(generator: str) -> str:
    parents = cmds.listRelatives(generator, parent=True, path=True) or []
    if len(parents) != 1 or cmds.nodeType(parents[0]) != CHARACTER_NODE_TYPE:
        raise GeneratorManagementError(
            f"Generator is not a direct child of a MotionMaker Character: {generator}"
        )
    return _long_name(parents[0])


def _generator_children(character: str) -> list[str]:
    children = cmds.listRelatives(character, children=True, path=True) or []
    return [_long_name(node) for node in children if cmds.nodeType(node) == GENERATOR_NODE_TYPE]


def _controller_transform(node: str | None, expected_shape: str) -> str:
    if not node or not cmds.objExists(node):
        return ""
    node = _long_name(node)
    if cmds.nodeType(node) == expected_shape:
        parents = cmds.listRelatives(node, parent=True, path=True) or []
        return _long_name(parents[0]) if parents else node
    return node


def _has_shape_type(node: str, expected_shape: str) -> bool:
    if not node or not cmds.objExists(node):
        return False
    if cmds.nodeType(node) == expected_shape:
        return True
    shapes = cmds.listRelatives(node, shapes=True, path=True) or []
    return any(cmds.nodeType(shape) == expected_shape for shape in shapes)


def _other_connected_generators(node: str, generator: str) -> list[str]:
    if not node or not cmds.objExists(node):
        return []
    plug = f"{node}.message"
    connected = cmds.listConnections(
        plug, source=False, destination=True, type=GENERATOR_NODE_TYPE
    ) or []
    current = _long_name(generator)
    return sorted({_long_name(item) for item in connected if _long_name(item) != current})


def _is_read_only(node: str) -> bool:
    try:
        if cmds.referenceQuery(node, isNodeReferenced=True):
            return True
    except Exception:
        pass
    try:
        return bool((cmds.lockNode(node, query=True, lock=True) or [False])[0])
    except Exception:
        return True


def _long_name(node: str | None) -> str:
    if not node:
        return ""
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else str(node)


def _unique(nodes: list[str]) -> list[str]:
    result = []
    seen = set()
    for node in nodes:
        node = _long_name(node)
        if node and node not in seen:
            seen.add(node)
            result.append(node)
    return result
