"""MotionMaker Extended Editor.

Run inside Maya 2027::

    import motionmaker_extended
    motionmaker_extended.show()
"""

from .launcher import close, restore, show

__all__ = ["show", "close", "restore"]
__version__ = "0.16.1"
