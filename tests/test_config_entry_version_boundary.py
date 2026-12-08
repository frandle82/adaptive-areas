"""The ConfigEntry major version is the downgrade boundary."""

from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState, OperationNotAllowed
from homeassistant.core import HomeAssistant

import custom_components.adaptive_areas as integration
from custom_components.adaptive_areas.config_flow import ConfigFlow
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DOMAIN,
    AdaptiveConfigEntryVersion,
)

MAJOR = int(AdaptiveConfigEntryVersion.MAJOR)
MINOR = int(AdaptiveConfigEntryVersion.MINOR)

AGGREGATION = {CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 1}}
STORED: dict[str, dict[str, Any]] = {
    "global": {
        "data": {"global_entry": True},
        "options": {"areas": {}, "lifecycles": {"kitchen": {"id": "abc"}}},
        "unique_id": "adaptive_areas_global",
    },
    "legacy": {
        "data": {"id": "kitchen", "name": "Kitchen", "type": "interior"},
        "options": {CONF_ENABLED_FEATURES: AGGREGATION},
        "unique_id": "kitchen",
    },
}
STORES = {
    "energy_aggregate.kitchen": {"total": 500.0},
    "adaptive_areas.cleaning_tracker.kitchen": {"usage": 7200},
}


def _entry(kind: str, version: int, minor: int = MINOR) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        version=version,
        minor_version=minor,
        entry_id=f"entry_{kind}",
        **deepcopy(STORED[kind]),
    )


def _snapshot(entry: MockConfigEntry) -> tuple[Any, ...]:
    return (
        entry.version,
        entry.minor_version,
        deepcopy(dict(entry.data)),
        deepcopy(dict(entry.options)),
    )


def _fill_stores(hass_storage: dict[str, Any]) -> None:
    for key, data in STORES.items():
        hass_storage[key] = {
            "version": 1,
            "minor_version": 1,
            "key": key,
            "data": deepcopy(data),
        }


def _raise_major(monkeypatch: pytest.MonkeyPatch) -> None:
    """Behave like a later release that raised the major version."""
    monkeypatch.setattr(
        integration,
        "AdaptiveConfigEntryVersion",
        SimpleNamespace(MAJOR=MAJOR + 1, MINOR=MINOR),
    )
    monkeypatch.setattr(ConfigFlow, "VERSION", MAJOR + 1)


@pytest.mark.parametrize("kind", ["global", "legacy"])
async def test_a_higher_major_version_is_refused_and_nothing_is_written(
    hass: HomeAssistant, hass_storage: dict[str, Any], kind: str
) -> None:
    """Home Assistant refuses the entry before any integration code runs."""
    _fill_stores(hass_storage)
    stores = deepcopy({key: hass_storage[key] for key in STORES})
    entry = _entry(kind, MAJOR + 1)
    entry.add_to_hass(hass)
    stored = _snapshot(entry)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    with pytest.raises(OperationNotAllowed):
        await hass.config_entries.async_reload(entry.entry_id)
    assert _snapshot(entry) == stored
    assert {key: hass_storage[key] for key in STORES} == stores


async def test_a_refused_entry_loads_again_after_the_upgrade(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a restart with the newer release the unchanged entry loads."""
    refused = _entry("global", MAJOR + 1)
    refused.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(refused.entry_id)
    stored = _snapshot(refused)
    await hass.config_entries.async_remove(refused.entry_id)

    # A restart builds a new entry object from the same stored values.
    _raise_major(monkeypatch)
    entry = _entry("global", MAJOR + 1)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _snapshot(entry) == stored
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("kind", ["global", "legacy"])
async def test_the_migration_never_lowers_a_higher_major_version(
    hass: HomeAssistant, kind: str
) -> None:
    """The integration refuses on its own, for both kinds of entry."""
    entry = _entry(kind, MAJOR + 1)
    entry.add_to_hass(hass)
    stored = _snapshot(entry)

    assert not await integration.async_migrate_entry(hass, entry)
    assert _snapshot(entry) == stored


@pytest.mark.parametrize("kind", ["global", "legacy"])
async def test_a_later_major_version_does_not_repeat_the_aggregate_migration(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A missing selection on a 2.12 entry keeps meaning the current defaults."""
    entry = _entry(kind, MAJOR)
    if kind == "global":
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=MAJOR,
            minor_version=MINOR,
            data={"global_entry": True},
            options={"areas": {"kitchen": {CONF_ENABLED_FEATURES: AGGREGATION}}},
        )
    entry.add_to_hass(hass)
    _raise_major(monkeypatch)

    assert await integration.async_migrate_entry(hass, entry)

    area = (
        entry.options["areas"]["kitchen"] if kind == "global" else dict(entry.options)
    )
    assert area[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION] == {
        CONF_AGGREGATES_MIN_ENTITIES: 1
    }
