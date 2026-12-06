"""Meta Area secondary states follow the configured calculation mode over child Areas."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
import pytest

from custom_components.adaptive_areas.const import (
    CONF_SECONDARY_STATES,
    CONF_SECONDARY_STATES_CALCULATION_MODE,
    AreaStates,
    CalculationMode,
)
from tests.test_dashboard_presence_state import multi_area  # noqa: F401
from tests.test_meta_area_brightness import (
    _child_entity,
    _meta_entity,
    _meta_with_children,
)

pytestmark = pytest.mark.usefixtures("multi_area")


def _report(hass: HomeAssistant, slugs: list[str], with_sleep: int) -> None:
    """Let the first ``with_sleep`` children report SLEEP."""
    for index, slug in enumerate(slugs):
        states = [str(AreaStates.SLEEP)] if index < with_sleep else []
        hass.states.async_set(_child_entity(slug), "off", {"states": states})


@pytest.mark.parametrize(
    ("mode", "sleeping", "expected"),
    [
        (CalculationMode.ANY, 1, True),
        (CalculationMode.ANY, 0, False),
        (CalculationMode.ALL, None, True),
        (CalculationMode.ALL, 1, False),
        (CalculationMode.MAJORITY, None, True),
        (CalculationMode.MAJORITY, 0, False),
    ],
)
async def test_meta_secondary_state_calculation_modes(
    hass: HomeAssistant, mode, sleeping, expected
) -> None:
    """ANY, ALL and MAJORITY decide a Meta Area's SLEEP state from its children."""
    meta = _meta_with_children(hass)
    children = meta.get_child_areas()
    sleeping = len(children) if sleeping is None else sleeping
    _report(hass, children, sleeping)
    meta.config.setdefault(CONF_SECONDARY_STATES, {})[
        CONF_SECONDARY_STATES_CALCULATION_MODE
    ] = str(mode)
    entity = _meta_entity(hass, meta)

    result = entity._get_secondary_states()

    assert (AreaStates.SLEEP in result) is expected
