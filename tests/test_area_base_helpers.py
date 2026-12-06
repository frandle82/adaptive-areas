"""Small accessors of the Area base class: states, features and type checks."""

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_ENVIRONMENT,
    AreaStates,
)

from tests.test_environment import _area


def test_has_configured_state_for_unknown_and_unconfigurable_states(
    hass: HomeAssistant,
) -> None:
    """Only states that map to an entity and a value count as configured."""
    area = _area(hass)
    assert area.has_configured_state("not-a-state") is False
    # DARK is derived from the Lux configuration and has no configurable entity.
    assert area.has_configured_state(AreaStates.DARK) is False


def test_feature_helpers_for_legacy_and_empty_configuration(
    hass: HomeAssistant,
) -> None:
    """Legacy list configuration and empty feature maps are handled without errors."""
    area = _area(hass, environment=False)
    assert area.has_feature(CONF_FEATURE_ENVIRONMENT) is False
    assert area.feature_config(CONF_FEATURE_ENVIRONMENT) == {}

    area.config[CONF_ENABLED_FEATURES] = [CONF_FEATURE_ENVIRONMENT]
    assert area.has_feature(CONF_FEATURE_ENVIRONMENT) is True


def test_area_type_predicates(hass: HomeAssistant) -> None:
    """Interior Areas are interior and neither meta nor exterior."""
    area = _area(hass)
    assert area.is_interior() is True
    assert area.is_meta() is False
    assert area.is_exterior() is False
