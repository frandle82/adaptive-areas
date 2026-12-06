"""Switch platform setup: one failing feature switch never blocks the others."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas import switch as platform


class _Boom:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("cannot build")


class _Ok:
    def __init__(self, area):
        self.area = area


async def test_each_switch_failure_is_logged_and_others_are_added(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Construction errors are logged per switch; the remaining switches still load."""
    area = SimpleNamespace(
        hass=hass,
        name="Kitchen",
        adaptive_entities={},
        has_feature=lambda _feature: True,
        is_meta=lambda: False,
    )
    added: list = []

    with (
        patch.object(platform, "PresenceHoldSwitch", _Boom),
        patch.object(platform, "LightControlSwitch", _Boom),
        patch.object(platform, "MediaPlayerControlSwitch", _Boom),
        patch.object(platform, "FanControlSwitch", _Boom),
        patch.object(platform, "_build_switch_groups", _Boom),
        patch.object(platform, "ClimateControlSwitch", _Ok),
    ):
        await platform._async_setup_area(hass, area, added.extend)

    for name in (
        "presence hold",
        "light control",
        "media player control",
        "fan control",
        "switch groups",
    ):
        assert f"Error loading {name}" in caplog.text
    assert [type(e) for e in added] == [_Ok]
    assert SWITCH_DOMAIN == "switch"


async def test_climate_switch_failure_is_logged(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing climate switch is logged and nothing is added."""
    area = SimpleNamespace(
        hass=hass,
        name="Kitchen",
        adaptive_entities={},
        has_feature=lambda feature: feature
        == platform.AdaptiveAreasFeatures.CLIMATE_CONTROL,
        is_meta=lambda: False,
    )
    added: list = []
    with patch.object(platform, "ClimateControlSwitch", _Boom):
        await platform._async_setup_area(hass, area, added.extend)
    assert "Error loading climate control switch" in caplog.text
    assert added == []
