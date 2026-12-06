"""Source helpers: automatic light group members and numeric source values."""

from types import SimpleNamespace

import pytest

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State

from custom_components.adaptive_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_ACCENT_LIGHTS_ACTIVATION,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACTIVATION,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACTIVATION,
    LIGHT_GROUP_ACTIVATION_DISABLED,
    LIGHT_GROUP_ACTIVATION_OCCUPIED,
)
from custom_components.adaptive_areas.helpers import sources


def test_automatic_members_skip_disabled_groups_and_accept_single_strings() -> None:
    """Disabled groups never count; a single entity may be stored as a string."""
    groups = {
        CONF_OVERHEAD_LIGHTS: ["light.a", "light.b"],
        CONF_SLEEP_LIGHTS: ["light.sleep"],  # disabled by default
        CONF_ACCENT_LIGHTS: "light.accent",
        CONF_ACCENT_LIGHTS_ACTIVATION: LIGHT_GROUP_ACTIVATION_OCCUPIED,
        CONF_TASK_LIGHTS: ["light.task"],
        CONF_TASK_LIGHTS_ACTIVATION: LIGHT_GROUP_ACTIVATION_DISABLED,
    }
    assert sources.automatic_member_activations(groups) == [
        "light.a",
        "light.b",
        "light.accent",
    ]
    assert sources.automatic_member_activations(None) == []
    assert (
        sources.automatic_member_activations(
            {CONF_OVERHEAD_LIGHTS: None, CONF_OVERHEAD_LIGHTS_ACTIVATION: "occupied"}
        )
        == []
    )


async def test_automatic_group_lights_resolve_nested_groups(
    hass: HomeAssistant,
) -> None:
    """Group members expand to physical lights; unknown members are kept, not dropped."""
    hass.states.async_set("light.lamp", "on")
    hass.states.async_set("light.grp", "on", {"entity_id": ["light.lamp"]})

    def area(groups):
        return SimpleNamespace(hass=hass, feature_config=lambda _feature: groups)

    assert sources.automatic_group_lights(area({})) == frozenset()
    assert sources.automatic_group_lights(area(None)) == frozenset()

    lights = sources.automatic_group_lights(
        area({CONF_OVERHEAD_LIGHTS: ["light.grp", "light.not_there"]})
    )
    assert "light.lamp" in lights
    assert "light.not_there" in lights


@pytest.mark.parametrize(
    "state,expected",
    [
        (None, None),
        (State("sensor.x", STATE_UNKNOWN), None),
        (State("sensor.x", STATE_UNAVAILABLE), None),
        (State("sensor.x", "abc"), None),
        (State("sensor.x", "nan"), None),
        (State("sensor.x", "inf"), None),
        (State("sensor.x", "12.5"), 12.5),
        (State("sensor.x", "-3"), -3.0),
    ],
)
def test_numeric_state_value_never_invents_a_value(state, expected) -> None:
    """Unknown, unavailable and non-finite states give no value, not a default."""
    assert sources._numeric_state_value(state) == expected
