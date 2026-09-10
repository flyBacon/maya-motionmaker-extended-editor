"""Compatibility aliases for MotionMaker Extended 0.4 scripts.

New code should import :mod:`motionmaker_extended.clip_manager`. Legacy scene
metadata names remain unchanged, so old scenes load without user action.
"""

from .clip_manager import *  # noqa: F401,F403
from .clip_manager import (
    ClipManager as TakeManager,
    ClipManagerError as TakeManagerError,
    ClipOverlapError as TakeOverlapError,
    ClipRecord as TakeRecord,
    ClipReferenceError as TakeReferenceError,
    ResolvedClip as ResolvedTake,
    focus_clip as focus_take,
    generate_clip as generate_take,
)

DEFAULT_TAKE_LENGTH = DEFAULT_CLIP_LENGTH
DEFAULT_GAP = 0.0
