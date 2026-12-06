"""``entity.py`` re-exports the base entities without a second definition."""

import subprocess
import sys

from custom_components.adaptive_areas import entity
from custom_components.adaptive_areas.base import entities


def test_entity_module_reexports_the_existing_classes() -> None:
    """Same objects, defined once in ``base/entities.py``."""
    assert entity.AdaptiveEntity is entities.AdaptiveEntity
    assert entity.BinaryAdaptiveEntity is entities.BinaryAdaptiveEntity
    assert entity.AdaptiveEntity.__module__.endswith("base.entities")
    assert sorted(entity.__all__) == ["AdaptiveEntity", "BinaryAdaptiveEntity"]


def test_entity_module_defines_no_class_of_its_own() -> None:
    """No duplicate classes: everything public in ``entity`` comes from elsewhere."""
    own = [
        name
        for name, value in vars(entity).items()
        if isinstance(value, type) and value.__module__ == entity.__name__
    ]
    assert own == []


def test_entity_module_imports_first_without_a_cycle() -> None:
    """Importing ``entity`` in a fresh interpreter works on its own."""
    result = subprocess.run(
        [sys.executable, "-c", "import custom_components.adaptive_areas.entity"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-600:]
