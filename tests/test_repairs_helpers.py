"""Pure helpers of the Repairs module."""

import pytest

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas import repairs
from custom_components.adaptive_areas.const import CONF_ENABLED_FEATURES


async def test_unsupported_repair_issue_is_rejected(hass: HomeAssistant) -> None:
    """Only the migration issue creates a fix flow."""
    with pytest.raises(ValueError, match="unsupported repair issue"):
        await repairs.async_create_fix_flow(hass, "some_other_issue", None)


def test_enabled_features_accepts_dict_list_and_garbage() -> None:
    """Current, legacy list and invalid feature storage all normalise to a mapping."""
    assert repairs._enabled_features({CONF_ENABLED_FEATURES: {"light": {"a": 1}}}) == {
        "light": {"a": 1}
    }
    assert repairs._enabled_features({CONF_ENABLED_FEATURES: ["light", "fan"]}) == {
        "light": {},
        "fan": {},
    }
    assert repairs._enabled_features({CONF_ENABLED_FEATURES: "light"}) == {}
    assert repairs._enabled_features({}) == {}


def test_entity_references_ignore_non_mapping_values() -> None:
    """Non-mapping configuration values yield no references and never raise."""
    assert list(repairs._iter_entity_references("not-a-dict")) == []
    assert repairs.configured_entity_references({}) == set()
