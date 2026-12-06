"""Base entities of Adaptive Areas under the standard integration import path.

Home Assistant integrations conventionally expose their base entity from ``entity.py``.
The classes are defined in ``base/entities.py``; this module only re-exports them, so
there is exactly one definition and existing imports keep working.
"""

from custom_components.adaptive_areas.base.entities import (
    AdaptiveEntity,
    BinaryAdaptiveEntity,
)

__all__ = ["AdaptiveEntity", "BinaryAdaptiveEntity"]
