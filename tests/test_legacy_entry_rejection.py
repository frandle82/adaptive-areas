"""Entries of earlier Adaptive Areas formats are refused, never converted or deleted."""

import logging
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.adaptive_areas import async_migrate_entry
from custom_components.adaptive_areas.config_flow import ConfigFlow
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    area_device_identifier,
)
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import get_basic_config_entry_data, global_config_entry

CURRENT = (AdaptiveConfigEntryVersion.MAJOR, AdaptiveConfigEntryVersion.MINOR)


def _single_area_entry(version: int, minor: int) -> MockConfigEntry:
    """Build a single-Area entry of an earlier format."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    return MockConfigEntry(
        domain=DOMAIN,
        data=data,
        options=dict(data),
        version=version,
        minor_version=minor,
    )


@pytest.mark.parametrize(("version", "minor"), [(1, 1), (2, 8), (2, 12)])
async def test_single_area_entry_is_refused_unchanged(
    hass, caplog, version: int, minor: int
) -> None:
    """A single-Area entry is neither migrated nor written."""
    entry = _single_area_entry(version, minor)
    entry.add_to_hass(hass)
    data, options = dict(entry.data), dict(entry.options)

    with caplog.at_level(logging.ERROR):
        assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert (entry.version, entry.minor_version) == (version, minor)
    assert dict(entry.data) == data
    assert dict(entry.options) == options
    assert "not supported any more" in caplog.text


@pytest.mark.parametrize("minor", [0, AdaptiveConfigEntryVersion.MINOR - 1])
async def test_global_entry_of_an_older_format_is_refused_unchanged(
    hass, minor: int
) -> None:
    """A GlobalEntry below the current minor version is not migrated either."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=GLOBAL_ENTRY_UNIQUE_ID,
        data={CONF_GLOBAL_ENTRY: True},
        options={CONF_GLOBAL_OPTIONS: {}, CONF_AREAS: {}},
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=minor,
    )
    entry.add_to_hass(hass)
    options = dict(entry.options)

    assert not await async_migrate_entry(hass, entry)

    assert entry.minor_version == minor
    assert dict(entry.options) == options


async def test_current_global_entry_needs_no_migration(hass) -> None:
    """The current version is accepted as it is."""
    entry = global_config_entry()
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert (entry.version, entry.minor_version) == CURRENT


async def test_future_major_version_is_not_migrated(hass, caplog) -> None:
    """A downgrade from a later version writes nothing."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_GLOBAL_ENTRY: True},
        version=AdaptiveConfigEntryVersion.MAJOR + 1,
    )
    entry.add_to_hass(hass)

    with caplog.at_level(logging.WARNING):
        assert not await async_migrate_entry(hass, entry)

    assert "downgrade" in caplog.text
    assert entry.version == AdaptiveConfigEntryVersion.MAJOR + 1


async def test_refusal_keeps_the_registries_untouched(hass) -> None:
    """Refusing an entry never removes its devices or entities."""
    entry = _single_area_entry(*CURRENT)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={area_device_identifier(DEFAULT_MOCK_AREA.value)},
    )
    entity = er.async_get(hass).async_get_or_create(
        "switch", DOMAIN, "legacy_unique_id", config_entry=entry, device_id=device.id
    )

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert dr.async_get(hass).async_get(device.id) is not None
    assert er.async_get(hass).async_get(entity.entity_id) is not None
    assert hass.config_entries.async_get_entry(entry.entry_id) is entry


@pytest.mark.parametrize("current", [False, True])
async def test_user_flow_never_replaces_an_existing_entry(hass, current: bool) -> None:
    """A new installation is created only when no entry of any format exists."""
    existing = global_config_entry() if current else _single_area_entry(2, 12)
    existing.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [existing]


async def test_new_installation_creates_the_current_global_entry(hass) -> None:
    """A fresh installation creates exactly the supported structure."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == "create_entry"
    entry: Any = result["result"]
    assert (entry.version, entry.minor_version) == CURRENT
    assert entry.unique_id == GLOBAL_ENTRY_UNIQUE_ID
    assert dict(entry.data) == {CONF_GLOBAL_ENTRY: True}
    assert dict(entry.options) == {CONF_GLOBAL_OPTIONS: {}, CONF_AREAS: {}}


def test_the_flow_offers_no_options_flow() -> None:
    """The GlobalEntry is configured in the panel only."""
    assert not ConfigFlow.async_supports_options_flow(global_config_entry())
