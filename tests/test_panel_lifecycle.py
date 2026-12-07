"""The sidebar panel follows the config entries of the integration.

Found on HAOS: after the only GlobalEntry was removed, the panel stayed in the sidebar
until a restart and still offered to add Areas. Real config entries, the real panel
registry of the frontend and the real WebSocket handlers; only the HTTP server that
would serve the static files is replaced.
"""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.frontend import EVENT_PANELS_UPDATED, async_panel_exists
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas import websocket
from custom_components.adaptive_areas.const import DOMAIN
from tests.test_global_entry_lifecycle import _global_entry, _setup

PANEL = "adaptive-areas"


@pytest.fixture
async def static_paths(hass: HomeAssistant) -> AsyncMock:
    """Provide a frontend for the panel registry and count static registrations."""
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")
    with patch.object(
        hass.http, "async_register_static_paths", new_callable=AsyncMock
    ) as register:
        yield register


def _entry(hass: HomeAssistant, **kwargs) -> MockConfigEntry:
    """Add a further entry of the integration that is not set up."""
    entry = MockConfigEntry(domain=DOMAIN, **kwargs)
    entry.add_to_hass(hass)
    return entry


async def _remove(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_registers_and_reload_keeps_one_panel(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """A reload neither removes nor registers the panel a second time."""
    entry = _global_entry({})
    await _setup(hass, entry)
    assert async_panel_exists(hass, PANEL)

    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert async_panel_exists(hass, PANEL)
    static_paths.assert_awaited_once()


async def test_removing_the_last_entry_removes_the_panel(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """Without an entry there is no panel; adding the integration again restores it."""
    entry = _global_entry({})
    await _setup(hass, entry)

    await _remove(hass, entry)
    assert not async_panel_exists(hass, PANEL)

    again = _global_entry({})
    again.add_to_hass(hass)
    assert await hass.config_entries.async_setup(again.entry_id)
    await hass.async_block_till_done()
    assert async_panel_exists(hass, PANEL)
    # The static route cannot be unregistered, so it is registered once per run.
    static_paths.assert_awaited_once()


async def test_a_remaining_entry_keeps_the_panel(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """Only the last entry takes the panel with it."""
    entry = _global_entry({})
    await _setup(hass, entry)
    other = _entry(hass, unique_id="other")

    await _remove(hass, other)
    assert async_panel_exists(hass, PANEL)

    other = _entry(hass, unique_id="other", state=ConfigEntryState.LOADED)
    await _remove(hass, entry)
    assert async_panel_exists(hass, PANEL)

    await _remove(hass, other)
    assert not async_panel_exists(hass, PANEL)


async def test_an_ignored_entry_does_not_keep_the_panel(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """An ignored discovery is not a configured integration."""
    entry = _global_entry({})
    await _setup(hass, entry)
    _entry(hass, unique_id="ignored", source=SOURCE_IGNORE)

    await _remove(hass, entry)
    assert not async_panel_exists(hass, PANEL)


async def test_failed_setup_leaves_no_panel_after_removal(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """The panel exists while the failed entry does, and goes with it."""
    entry = _global_entry({})
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries,
        "async_forward_entry_setups",
        side_effect=RuntimeError("boom"),
    ):
        await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
    assert entry.state is not ConfigEntryState.LOADED

    await _remove(hass, entry)
    assert not async_panel_exists(hass, PANEL)


async def test_failed_unload_keeps_the_panel_until_removal(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """FAILED_UNLOAD keeps the entry and its panel; deleting it removes both."""
    entry = _global_entry({})
    await _setup(hass, entry)

    with patch.object(
        hass.config_entries, "async_unload_platforms", new_callable=Mock
    ) as unload:
        unload.side_effect = AsyncMock(return_value=False)
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    assert async_panel_exists(hass, PANEL)

    await _remove(hass, entry)
    assert not async_panel_exists(hass, PANEL)
    assert getattr(entry, "runtime_data", None) is None


async def test_commands_answer_in_a_controlled_way_after_removal(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """Commands cannot be unregistered; an open panel gets errors, not crashes."""
    entry = _global_entry({})
    await _setup(hass, entry)
    await _remove(hass, entry)
    connection = Mock(user=Mock(is_admin=True), subscriptions={})

    for handler, message in (
        (websocket.websocket_get_overview, {}),
        (websocket.websocket_get_area_configuration, {}),
        (websocket.websocket_create_area, {"area_id": "x", "options": {}}),
        (websocket.websocket_create_meta_area, {"area_id": "global"}),
        (websocket.websocket_delete_area, {"area_id": "x"}),
    ):
        connection.reset_mock()
        handler(hass, connection, {"id": 1, **message})
        await hass.async_block_till_done()
        connection.send_result.assert_called_once()
        result = connection.send_result.call_args.args[1]
        if message:
            assert result["ok"] is False
        else:
            assert result["areas"] == []
        connection.send_error.assert_not_called()
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_reload_never_takes_the_panel_away(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """An open panel must not be torn down by a reload, so nothing is re-registered."""
    entry = _global_entry({})
    await _setup(hass, entry)
    updates = []
    hass.bus.async_listen(
        EVENT_PANELS_UPDATED, callback(lambda event: updates.append(event))
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert updates == []
    assert async_panel_exists(hass, PANEL)


@pytest.mark.parametrize("how", ["disable", "unload"])
async def test_no_active_entry_means_no_panel(
    hass: HomeAssistant, static_paths: AsyncMock, how: str
) -> None:
    """Disabling or unloading the last entry removes the panel until it is back."""
    entry = _global_entry({})
    await _setup(hass, entry)
    updates = []
    hass.bus.async_listen(
        EVENT_PANELS_UPDATED, callback(lambda event: updates.append(event))
    )

    if how == "disable":
        await hass.config_entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER
        )
    else:
        assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not async_panel_exists(hass, PANEL)

    if how == "disable":
        await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    else:
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert async_panel_exists(hass, PANEL)
    assert len(updates) == 2
    static_paths.assert_awaited_once()


async def test_disabling_an_entry_whose_setup_failed_removes_the_panel(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """Home Assistant unloads such an entry without calling the integration."""
    entry = _global_entry({})
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries,
        "async_forward_entry_setups",
        side_effect=RuntimeError("boom"),
    ):
        await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
    assert async_panel_exists(hass, PANEL)

    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()

    assert not async_panel_exists(hass, PANEL)


async def test_commands_leave_a_disabled_entry_unchanged(
    hass: HomeAssistant, static_paths: AsyncMock
) -> None:
    """A browser tab that is still open must not edit what is switched off."""
    entry = _global_entry({})
    await _setup(hass, entry)
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()
    before = dict(entry.options)
    connection = Mock(user=Mock(is_admin=True), subscriptions={})

    for handler, message in (
        (websocket.websocket_get_overview, {}),
        (
            websocket.websocket_update_global_configuration,
            {"options": {"weather_entity": None}},
        ),
        (websocket.websocket_create_meta_area, {"area_id": "global"}),
        (websocket.websocket_delete_area, {"area_id": "x"}),
    ):
        connection.reset_mock()
        handler(hass, connection, {"id": 1, **message})
        await hass.async_block_till_done()
        connection.send_result.assert_called_once()
        connection.send_error.assert_not_called()
    assert dict(entry.options) == before
