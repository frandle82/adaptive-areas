"""Switching a light group by hand from the Control Center.

Real entry, real group entities and lamps, the real WebSocket API. Assertions separate
the light actions that were called from the states the lamps reported.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_META_LIGHT_HIERARCHY,
    DOMAIN,
)
from tests.mocks import MockLight
from tests.test_global_entry_lifecycle import DARK_LUX, _lux, _motion, _reload
from tests.test_meta_light_hierarchy import Scene, make_scene

BRIGHT_LUX = "500"
SWITCH_COMMAND = "adaptive_areas/switch_light_group"


def group(name: str, category: str = "overhead_lights") -> str:
    """Entity ID of a light group of one of the scene's Areas."""
    return f"light.adaptive_areas_light_groups_{name}_{category}"


class Panel:
    """The Control Center's requests, and the light actions Home Assistant called."""

    def __init__(self, hass: HomeAssistant, scene: Scene, client: Any) -> None:
        """Record every light action with its user."""
        self.hass = hass
        self.scene = scene
        self.client = client
        self.users: list[tuple[str, str, str | None]] = []

        @callback
        def _record(event: Event) -> None:
            if event.data["domain"] != "light":
                return
            target = event.data["service_data"].get("entity_id")
            for entity_id in [target] if isinstance(target, str) else target or []:
                self.users.append(
                    (event.data["service"], entity_id, event.context.user_id)
                )

        hass.bus.async_listen("call_service", _record)

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        """Send one WebSocket command and let Home Assistant settle."""
        await self.client.send_json_auto_id(message)
        response = await self.client.receive_json()
        await self.hass.async_block_till_done()
        return response

    async def switch(
        self, name: str, on: bool, category: str = "overhead_lights"
    ) -> dict[str, Any]:
        """Press On or Off."""
        return await self.request(
            {
                "type": SWITCH_COMMAND,
                "area_id": name,
                "category": category,
                "on": on,
            }
        )

    async def controls(self, name: str) -> list[dict[str, Any]]:
        """Read the groups the Room details offer."""
        response = await self.request(
            {"type": "adaptive_areas/get_area", "area_id": name}
        )
        assert response["success"], response
        return response["result"]["light_group_controls"]

    @property
    def calls(self) -> list[tuple[str, str]]:
        """Light actions as (service, entity_id)."""
        return [(service, target) for service, target, _user in self.users]

    def state(self, entity_id: str) -> str:
        """State of an entity."""
        return self.hass.states.get(entity_id).state

    def override(self, name: str, category: str = "overhead_lights") -> bool:
        """Whether a group reports a manual override."""
        state = self.hass.states.get(group(name, category))
        return state.attributes.get("manual_override") is True


async def _panel(hass: HomeAssistant, hass_ws_client: Any, **scene: Any) -> Panel:
    built = await make_scene(hass, **{"hierarchy": False, **scene})
    return Panel(hass, built, await hass_ws_client(hass))


def _refused(response: dict[str, Any]) -> str:
    assert response["success"] is False, response
    return response["error"]["translation_key"]


# What is offered ---------------------------------------------------------------------


async def test_the_existing_groups_of_the_area_are_offered(
    hass, hass_ws_client
) -> None:
    """Only groups that exist, with their entity; no state is copied."""
    panel = await _panel(hass, hass_ws_client)
    controls = await panel.controls("hall")
    assert [(c["category"], c["entity_id"], c["meta_claim"]) for c in controls] == [
        ("overhead_lights", group("hall"), None),
        ("all_lights", group("hall", "all_lights"), None),
    ]
    assert controls[1]["activation"] is None
    assert not {"state", "manual_override", "available"} & set(controls[0])
    assert await panel.controls("interior") == []  # a Meta Area offers none


async def test_non_administrators_get_neither_groups_nor_the_command(
    hass, hass_ws_client, hass_read_only_access_token
) -> None:
    """The server, not the panel, is the boundary."""
    panel = await _panel(hass, hass_ws_client)
    panel.client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await panel.switch("hall", True)
    assert response["success"] is False
    assert response["error"]["code"] == "unauthorized"
    area = await panel.request({"type": "adaptive_areas/get_area", "area_id": "hall"})
    assert "light_group_controls" not in area["result"]
    assert panel.calls == []


# Switching ---------------------------------------------------------------------------


async def test_on_and_off_use_the_native_group_action(hass, hass_ws_client) -> None:
    """The group is called with the user's Context and forwards to its lamps."""
    panel = await _panel(hass, hass_ws_client)
    lamp = panel.scene.lamps["hall"]
    response = await panel.switch("hall", True)
    assert response["success"] and response["result"] == {"sent": True}
    assert panel.calls == [("turn_on", group("hall")), ("turn_on", lamp)]
    assert all(user is not None for _service, _target, user in panel.users)
    assert panel.state(lamp) == STATE_ON
    panel.users.clear()
    assert (await panel.switch("hall", False))["success"]
    assert panel.calls == [("turn_off", group("hall")), ("turn_off", lamp)]
    assert panel.state(lamp) == STATE_OFF
    assert panel.state(panel.scene.lamps["office"]) == STATE_OFF


@pytest.mark.parametrize("on", [True, False])
async def test_a_group_already_in_that_state_is_no_intervention(
    hass, hass_ws_client, on
) -> None:
    """The action is carried out; nothing changes and no override starts."""
    panel = await _panel(hass, hass_ws_client)
    await _motion(hass, panel.scene.motion["hall"], STATE_ON)
    if not on:
        hass.states.async_set(panel.scene.motion["hall"], STATE_OFF)
        await hass.async_block_till_done()
    assert panel.state(group("hall")) == (STATE_ON if on else STATE_OFF)
    panel.users.clear()
    assert (await panel.switch("hall", on))["success"]
    assert panel.calls[0] == ("turn_on" if on else "turn_off", group("hall"))
    assert panel.override("hall") is False


async def test_two_quick_commands_are_carried_out_in_order(
    hass, hass_ws_client
) -> None:
    """The later command decides."""
    panel = await _panel(hass, hass_ws_client)
    for on in (True, False):
        assert (await panel.switch("hall", on))["success"]
    assert [service for service, target in panel.calls if target == group("hall")] == [
        "turn_on",
        "turn_off",
    ]
    assert panel.state(panel.scene.lamps["hall"]) == STATE_OFF


async def test_a_command_stays_inside_its_area(hass, hass_ws_client) -> None:
    """Each Area switches its own group and lamps."""
    panel = await _panel(hass, hass_ws_client)
    assert (await panel.switch("office", True, "all_lights"))["success"]
    assert {target for _service, target in panel.calls} == {
        group("office", "all_lights"),
        panel.scene.lamps["office"],
    }


async def test_a_shared_lamp_is_switched_by_either_group(hass, hass_ws_client) -> None:
    """A manual action switches the group's lamps, also shared ones, and nothing else."""
    panel = await _panel(hass, hass_ws_client, shared_lamp=True)
    assert (await panel.switch("office", True))["success"]
    assert {target for _service, target in panel.calls} == {
        group("office"),
        panel.scene.lamps["hall"],
    }


async def test_a_delayed_lamp_report_is_not_claimed_as_done(
    hass, hass_ws_client, monkeypatch
) -> None:
    """The command is sent; the state stays what the lamp reports."""
    panel = await _panel(hass, hass_ws_client)
    monkeypatch.setattr(MockLight, "turn_on", lambda self, **kwargs: None)
    response = await panel.switch("hall", True)
    assert response["result"] == {"sent": True}
    assert panel.state(group("hall")) == STATE_OFF
    hass.states.async_set(panel.scene.lamps["hall"], STATE_ON)
    await hass.async_block_till_done()
    assert panel.state(group("hall")) == STATE_ON


async def test_a_failing_action_is_reported(hass, hass_ws_client, monkeypatch) -> None:
    """A translated error; the state is unchanged."""
    panel = await _panel(hass, hass_ws_client)

    def _fail(self, **kwargs: Any) -> None:
        raise ValueError("device failure")

    monkeypatch.setattr(MockLight, "turn_on", _fail)
    response = await panel.switch("hall", True)
    assert _refused(response) == "light_group_command_failed"
    assert "device failure" not in response["error"]["message"]
    assert panel.state(group("hall")) == STATE_OFF


# Refusals ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("area", "category", "key"),
    [
        ("nowhere", "overhead_lights", "light_group_area_not_found"),
        ("hall", "sleep_lights", "light_group_not_found"),
        ("hall", "light.lamp_office", "light_group_not_found"),
        ("interior", "all_lights", "light_group_not_found"),
    ],
    ids=["unknown-area", "no-such-group", "entity-as-group", "meta-area"],
)
async def test_unknown_targets_switch_nothing(
    hass, hass_ws_client, area, category, key
) -> None:
    """The client names Areas and categories; anything else is refused."""
    panel = await _panel(hass, hass_ws_client)
    assert _refused(await panel.switch(area, True, category)) == key
    assert panel.calls == []


async def test_an_unavailable_group_is_refused(hass, hass_ws_client) -> None:
    """No action for a group Home Assistant cannot reach."""
    panel = await _panel(hass, hass_ws_client)
    hass.states.async_set(panel.scene.lamps["hall"], STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert panel.state(group("hall")) == STATE_UNAVAILABLE
    assert _refused(await panel.switch("hall", True)) == "light_group_unavailable"
    assert panel.calls == []


async def test_an_unknown_state_can_still_be_switched(hass, hass_ws_client) -> None:
    """Unknown is not unavailable: Home Assistant accepts the action."""
    panel = await _panel(hass, hass_ws_client)
    hass.states.async_set(panel.scene.lamps["hall"], STATE_UNKNOWN)
    await hass.async_block_till_done()
    assert panel.state(group("hall")) == STATE_UNKNOWN
    assert (await panel.switch("hall", True))["success"]


@pytest.mark.parametrize("disabled", [False, True], ids=["enabled", "disabled"])
async def test_nested_members_with_unreadable_content(
    hass, hass_ws_client, disabled
) -> None:
    """A registered member without a state could be a group of anything."""
    panel = await _panel(hass, hass_ws_client, office_kind="nested")
    ghost = er.async_get(hass).async_get_or_create(
        "light",
        "test",
        "ghost",
        disabled_by=er.RegistryEntryDisabler.USER if disabled else None,
    )
    nested = "light.nested_office"
    hass.states.async_set(
        nested,
        STATE_OFF,
        {"entity_id": [panel.scene.lamps["office"], ghost.entity_id]},
    )
    await hass.async_block_till_done()
    response = await panel.switch("office", True)
    if disabled:
        assert response["success"], response
        assert ("turn_on", nested) in panel.calls
    else:
        assert _refused(response) == "light_group_members_unknown"
        assert panel.calls == []


# Manual intervention and automation --------------------------------------------------


async def test_a_manual_on_is_kept_against_the_automation(hass, hass_ws_client) -> None:
    """Override as from anywhere in Home Assistant, ending when the Area is vacated."""
    panel = await _panel(hass, hass_ws_client)
    motion, lamp = panel.scene.motion["hall"], panel.scene.lamps["hall"]
    await _lux(hass, BRIGHT_LUX)
    await _motion(hass, motion, STATE_ON)
    panel.users.clear()
    assert (await panel.switch("hall", True))["success"]
    assert panel.override("hall") is True
    await _lux(hass, DARK_LUX)
    await _lux(hass, BRIGHT_LUX)  # would switch off without the override
    await _motion(hass, motion, STATE_ON)
    assert panel.state(lamp) == STATE_ON
    assert [c for c in panel.calls if c[0] == "turn_off"] == []
    await _motion(hass, motion, STATE_OFF)
    assert panel.override("hall") is False


async def test_a_manual_off_is_kept_against_the_automation(
    hass, hass_ws_client
) -> None:
    """Presence and brightness do not switch the group on again."""
    panel = await _panel(hass, hass_ws_client)
    motion, lamp = panel.scene.motion["hall"], panel.scene.lamps["hall"]
    await _motion(hass, motion, STATE_ON)
    assert panel.state(lamp) == STATE_ON
    panel.users.clear()
    assert (await panel.switch("hall", False))["success"]
    assert panel.override("hall") is True
    await _motion(hass, motion, STATE_ON)
    await _lux(hass, BRIGHT_LUX)
    await _lux(hass, DARK_LUX)
    assert panel.state(lamp) == STATE_OFF
    assert [c for c in panel.calls if c[0] == "turn_on"] == []


async def test_a_reload_keeps_the_override_and_replays_nothing(
    hass, hass_ws_client
) -> None:
    """The existing lifetime: a reload hands the choice over, without any command."""
    panel = await _panel(hass, hass_ws_client)
    await _motion(hass, panel.scene.motion["hall"], STATE_ON)
    assert (await panel.switch("hall", False))["success"]
    panel.users.clear()
    await _reload(hass, panel.scene.entry)
    assert panel.override("hall") is True
    assert panel.state(panel.scene.lamps["hall"]) == STATE_OFF
    assert panel.calls == []


async def test_a_meta_claim_is_shown_and_a_manual_action_wins(
    hass, hass_ws_client
) -> None:
    """Manual beats Meta, as documented; the claim itself is only reported."""
    panel = await _panel(hass, hass_ws_client, hierarchy=True, floor_off=["sleep"])
    await panel.scene.sleep("hall")
    await _motion(hass, panel.scene.motion["hall"], STATE_ON)
    assert [c["meta_claim"] for c in await panel.controls("hall")] == [
        "turn_off",
        "turn_off",
    ]
    assert (await panel.switch("hall", True))["success"]
    await panel.scene.sleep("office")
    await panel.scene.sleep("office", False)
    assert panel.state(panel.scene.lamps["hall"]) == STATE_ON


async def test_without_the_hierarchy_no_claim_is_reported(hass, hass_ws_client) -> None:
    """Meta states alone claim nothing."""
    panel = await _panel(hass, hass_ws_client, floor_off=["sleep"])
    assert not panel.scene.entry.options["global_options"].get(
        CONF_META_LIGHT_HIERARCHY
    )
    await panel.scene.sleep("hall")
    assert {c["meta_claim"] for c in await panel.controls("hall")} == {None}


# Lifecycle ---------------------------------------------------------------------------


async def test_unload_during_a_running_command(
    hass, hass_ws_client, monkeypatch
) -> None:
    """The running action ends; nothing follows it."""
    panel = await _panel(hass, hass_ws_client)
    gate, started = asyncio.Event(), asyncio.Event()

    async def _slow(self, **kwargs: Any) -> None:
        started.set()
        await gate.wait()

    monkeypatch.setattr(MockLight, "async_turn_on", _slow)
    await panel.client.send_json_auto_id(
        {
            "type": SWITCH_COMMAND,
            "area_id": "hall",
            "category": "overhead_lights",
            "on": True,
        }
    )
    await started.wait()
    assert await hass.config_entries.async_unload(panel.scene.entry.entry_id)
    sent = len(panel.calls)
    gate.set()
    response = await panel.client.receive_json()
    await hass.async_block_till_done()
    assert response["type"] == "result"
    assert len(panel.calls) == sent


async def test_a_removed_area_offers_nothing_to_switch(hass, hass_ws_client) -> None:
    """After removal the command is refused."""
    panel = await _panel(hass, hass_ws_client)
    areas = dict(panel.scene.entry.options[CONF_AREAS])
    del areas["hall"]
    hass.config_entries.async_update_entry(
        panel.scene.entry,
        options={**panel.scene.entry.options, CONF_AREAS: areas},
    )
    await _reload(hass, panel.scene.entry)
    assert _refused(await panel.switch("hall", True)) == "light_group_area_not_found"


@pytest.mark.parametrize("language", ["en", "de"])
async def test_every_refusal_is_translated(hass, hass_ws_client, language) -> None:
    """German and English texts for each error of the command."""
    await _panel(hass, hass_ws_client)
    texts = await async_get_translations(hass, language, "exceptions", [DOMAIN])
    for key in (
        "light_group_area_not_found",
        "light_group_not_found",
        "light_group_unavailable",
        "light_group_members_unknown",
        "light_group_command_failed",
    ):
        assert texts[f"component.{DOMAIN}.exceptions.{key}.message"]


def test_the_source_strings_carry_the_same_errors() -> None:
    """strings.json is what Hassfest validates: it must match the English texts."""
    base = Path("custom_components/adaptive_areas")
    source = json.loads((base / "strings.json").read_text(encoding="utf-8"))
    english = json.loads((base / "translations/en.json").read_text(encoding="utf-8"))
    assert source["exceptions"] == english["exceptions"]
