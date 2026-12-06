"""Edge paths of the integration entry points: rollback errors, downgrade, unload, migration."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas import (
    _async_rollback_setup,
    _migrate_area_evaluation_config,
    async_migrate_entry,
    async_unload_entry,
)
from custom_components.adaptive_areas.const import (
    DOMAIN,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasRuntime
from tests.runtime_helpers import clear_runtimes


async def test_rollback_continues_after_failing_cleanup_and_keeps_original_error(
    hass: HomeAssistant, caplog
) -> None:
    """Every cleanup step runs; failures are logged and noted on the original error."""
    entry = MockConfigEntry(domain=DOMAIN, title="Home", data={})
    entry.add_to_hass(hass)
    hass.config_entries.async_unload_platforms = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("platform boom")
    )
    unloaded: list[str] = []
    area = SimpleNamespace(
        id="kitchen",
        room_usage=SimpleNamespace(
            async_unload=AsyncMock(side_effect=ValueError("usage"))
        ),
        unload=lambda: unloaded.append("area"),
    )
    removed: list[str] = []
    listener_boom = MagicMock(side_effect=RuntimeError("listener"))
    error = RuntimeError("setup failed")

    runtime = AdaptiveAreasRuntime(
        areas={"kitchen": area},
        tracked_listeners=[listener_boom, lambda: removed.append("ok")],
    )
    entry.runtime_data = runtime

    await _async_rollback_setup(hass, entry, runtime, platforms=["sensor"], error=error)

    assert unloaded == ["area"]
    assert removed == ["ok"]
    assert "cleanup of platforms failed" in caplog.text
    assert any("room usage" in note for note in error.__notes__)
    assert str(error) == "setup failed"
    assert not hasattr(entry, "runtime_data")
    assert runtime.tracked_listeners == []


async def test_unload_of_entry_without_runtime_data_succeeds(
    hass: HomeAssistant,
) -> None:
    """An entry that was never set up unloads cleanly."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await async_unload_entry(hass, entry) is True
    clear_runtimes(hass)
    assert await async_unload_entry(hass, entry) is True


async def test_downgrade_from_a_future_version_is_not_migrated(
    hass: HomeAssistant, caplog
) -> None:
    """A newer stored major version is never rewritten."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"name": "Kitchen"},
        version=AdaptiveConfigEntryVersion.MAJOR + 1,
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is False
    assert "Major version downgrade detection" in caplog.text


def test_evaluation_migration_ignores_non_mapping_configuration() -> None:
    """Garbage configuration is returned unchanged and never raises."""
    assert _migrate_area_evaluation_config("broken") == ({}, False)
