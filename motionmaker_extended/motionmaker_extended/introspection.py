"""Read-only MotionMaker scene introspection used by the extension panel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import maya.cmds as cmds

from maya.plugin.motionMaker.nodes.momagenerator import node_interface as generator_interface


CHARACTER_NODE_TYPE = "momaCharacter"
GENERATOR_NODE_TYPE = "momaGenerator"
PATH_NODE_TYPE = "momaPathLocator"


@dataclass(frozen=True)
class GeneratorInfo:
    """A read-only snapshot of one Generator's useful diagnostic information."""

    node: str
    stock_visible: bool
    enabled: Optional[bool]
    path: str
    action_styles: tuple[str, ...]
    generation_range: tuple[float, ...]
    generation_starts: tuple[float, ...]
    errors: tuple[str, ...] = ()


def long_name(node: str | None) -> str:
    """Return a stable long DAG name when Maya can provide one."""

    if not node:
        return ""
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else str(node)


def generator_children(character: str) -> list[str]:
    """Return direct momaGenerator children in the same order as the stock Editor."""

    if not character or not cmds.objExists(character):
        return []
    children = cmds.listRelatives(character, children=True, path=True) or []
    return [long_name(child) for child in children if cmds.nodeType(child) == GENERATOR_NODE_TYPE]


def stock_visible_generator(character: str) -> str:
    """Return the Generator the shipped Editor exposes for this Character."""

    generators = generator_children(character)
    return generators[0] if generators else ""


def character_from_node(node: str | None) -> str:
    """Resolve a MotionMaker Character from a Character or descendant node."""

    if not node or not cmds.objExists(node):
        return ""

    node = long_name(node)
    if cmds.nodeType(node) == CHARACTER_NODE_TYPE:
        return node

    current = node
    while current:
        parents = cmds.listRelatives(current, parent=True, path=True) or []
        if not parents:
            break
        current = parents[0]
        if cmds.nodeType(current) == CHARACTER_NODE_TYPE:
            return long_name(current)

    return ""


def selected_character_from_editor(stock_editor) -> str:
    """Resolve the most relevant Character from the embedded Editor's own model."""

    view = stock_editor.outliner_view

    selected_characters = view.get_selected_characters()
    if selected_characters:
        return _node_name_from_nmc_item(selected_characters[0])

    selected_generators = view.get_selected_generators()
    if selected_generators:
        character = getattr(selected_generators[0], "character", None)
        return _node_name_from_nmc_item(character)

    selected_styles = view.get_selected_action_styles()
    if selected_styles:
        generator = getattr(selected_styles[0], "generator", None)
        character = getattr(generator, "character", None)
        return _node_name_from_nmc_item(character)

    loaded_characters = view.get_characters()
    if loaded_characters:
        return _node_name_from_nmc_item(loaded_characters[0])

    # The stock model can be empty until a Character is selected or pinned. This
    # fallback keeps the panel informative without changing the stock model.
    for selected in cmds.ls(selection=True, long=True) or []:
        character = character_from_node(selected)
        if character:
            return character

    return ""


def inspect_character(character: str) -> list[GeneratorInfo]:
    """Collect all direct Generators, including ones hidden by the stock Editor."""

    character = long_name(character)
    generators = generator_children(character)
    visible = generators[0] if generators else ""
    return [_inspect_generator(node, node == visible) for node in generators]


def _inspect_generator(node: str, stock_visible: bool) -> GeneratorInfo:
    errors: list[str] = []
    editor = generator_interface.NodeInterface(node)

    enabled = _safe_value(
        lambda: bool(editor.getGeneratorEnabled()), errors, "enabled", default=None
    )
    path = _safe_value(lambda: _path_transform(editor.getPathControl()), errors, "path", default="")

    action_styles: list[str] = []
    try:
        for index in editor.getActionStylesIndices() or []:
            action_node = editor.getActionControlNode(index)
            if action_node:
                action_styles.append(long_name(action_node))
    except Exception as exc:  # Maya nodes may be changing during a scene callback.
        errors.append(f"action styles: {exc}")

    generation_range = _safe_sequence(
        lambda: cmds.motionMaker(node, info="generation_range"), errors, "generation range"
    )
    generation_starts = _safe_sequence(
        lambda: cmds.motionMaker(node, info="generation_starts"), errors, "generation starts"
    )

    return GeneratorInfo(
        node=long_name(node),
        stock_visible=stock_visible,
        enabled=enabled,
        path=path,
        action_styles=tuple(action_styles),
        generation_range=generation_range,
        generation_starts=generation_starts,
        errors=tuple(errors),
    )


def _node_name_from_nmc_item(item) -> str:
    if item is None:
        return ""
    try:
        from maya.plugin.motionMaker import maya_wrapper

        return long_name(maya_wrapper.node_name_from_nmc_object(item))
    except Exception:
        return ""


def _path_transform(path_node: str | None) -> str:
    if not path_node or not cmds.objExists(path_node):
        return ""
    path_node = long_name(path_node)
    if cmds.nodeType(path_node) == PATH_NODE_TYPE:
        parents = cmds.listRelatives(path_node, parent=True, path=True) or []
        if parents:
            return long_name(parents[0])
    return path_node


def _safe_value(callable_, errors: list[str], label: str, default):
    try:
        return callable_()
    except Exception as exc:
        errors.append(f"{label}: {exc}")
        return default


def _safe_sequence(callable_, errors: list[str], label: str) -> tuple[float, ...]:
    value = _safe_value(callable_, errors, label, default=()) or ()
    try:
        return tuple(float(item) for item in value)
    except (TypeError, ValueError) as exc:
        errors.append(f"{label}: {exc}")
        return ()


def format_ranges(values: Sequence[float]) -> str:
    """Format the flat start/end list returned by generation_range."""

    if not values:
        return "—"
    pairs = []
    for index in range(0, len(values), 2):
        start = values[index]
        end = values[index + 1] if index + 1 < len(values) else None
        pairs.append(_format_number(start) if end is None else f"{_format_number(start)}–{_format_number(end)}")
    return "; ".join(pairs)


def format_numbers(values: Iterable[float]) -> str:
    return ", ".join(_format_number(value) for value in values) or "—"


def _format_number(value: float) -> str:
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:g}"
