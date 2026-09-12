"""Small semantic color layer for Extended action buttons."""

from __future__ import annotations


# Dark, low-saturation colors chosen to sit near Maya's native button greys.
# Layout, padding, typography and control geometry remain owned by Maya/Qt.
BUTTON_ROLES = {
    "clip_primary": ("#566f7b", "#637f8c", "#495e68", "#edf2f4"),
    "clip_secondary": ("#50616a", "#5b6e78", "#43525a", "#e5ecef"),
    "generate_primary": ("#47747a", "#53858c", "#3b6167", "#f0f5f5"),
    "generate_secondary": ("#526367", "#5e7176", "#465458", "#e5ebec"),
    "copy_primary":   ("#655f48", "#726b51", "#554f3d", "#eeeadd"),
    "copy_secondary": ("#595548", "#656052", "#4c493e", "#e5e1d6"),
    "paste_primary":  ("#4f6659", "#5a7465", "#43564b", "#eaf0eb"),
    "paste_secondary":("#4d5c52", "#58695d", "#414e46", "#e2e9e4"),
    "root_primary": ("#5d647f", "#6b7391", "#4f556c", "#eff0f5"),
    "destructive": ("#60494a", "#705456", "#503c3d", "#eadcdd"),
}

_DISABLED_BACKGROUND = "#484a4b"
_DISABLED_TEXT = "#777a7c"


def button_style(role: str) -> str:
    """Return one restrained stylesheet without changing Maya control geometry."""

    try:
        normal, hover, pressed, text = BUTTON_ROLES[role]
    except KeyError as exc:
        raise ValueError("Unknown semantic button role: " + str(role)) from exc
    return f"""
QPushButton {{
    background-color: {normal};
    color: {text};
}}
QPushButton:hover {{
    background-color: {hover};
}}
QPushButton:pressed {{
    background-color: {pressed};
}}
QPushButton:disabled {{
    background-color: {_DISABLED_BACKGROUND};
    color: {_DISABLED_TEXT};
}}
""".strip()


def apply_button_roles(assignments) -> None:
    """Apply semantic roles from an iterable of ``(button, role)`` pairs."""

    for button, role in assignments:
        button.setProperty("mmeSemanticRole", role)
        button.setStyleSheet(button_style(role))
