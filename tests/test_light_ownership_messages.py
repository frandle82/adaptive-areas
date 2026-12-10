"""Localized light messages: the input check, in every language file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    LIGHT_SAVE_ERRORS,
)

BASE = Path("custom_components/adaptive_areas")
FILES = {
    "strings": BASE / "strings.json",
    "en": BASE / "translations/en.json",
    "de": BASE / "translations/de.json",
}
DASHBOARD = {
    "en": BASE / "dashboard_texts/en.json",
    "de": BASE / "dashboard_texts/de.json",
}
REMOVED = (
    "light_ownership_conflict_overhead",
    "light_ownership_conflict_sleep",
    "light_ownership_conflict_accent",
    "light_ownership_conflict_task",
    "light_group_unresolved",
    "pickerAssignedTo",
    "pickerAssignedToArea",
    "lxGroupOwnershipBlocked",
    "ownership_conflict",
)


@pytest.mark.parametrize("lang", ["en", "de"])
def test_every_save_error_exists_and_names_the_light(lang: str) -> None:
    """Every save error is in the panel texts and carries the entity id placeholder."""
    texts = json.loads(DASHBOARD[lang].read_text(encoding="utf-8"))
    for key in LIGHT_SAVE_ERRORS:
        assert "{light}" in texts[key], f"{key} in {lang}"


@pytest.mark.parametrize("path", [*FILES.values(), *DASHBOARD.values()], ids=str)
def test_no_text_refuses_or_locks_a_shared_lamp(path: Path) -> None:
    """The former refusal and picker lock texts are gone."""
    raw = path.read_text(encoding="utf-8")
    for key in REMOVED:
        assert f'"{key}"' not in raw, key
