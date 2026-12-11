"""Meta Area light control: blocked service calls and claim hand-overs (Phase 21a).

Slow or failing light services are simulated with a gate in front of the real service.
Every assertion is about the light service calls that were sent or left out.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from custom_components.adaptive_areas.light import _META_CONTROL
from tests.test_global_entry_lifecycle import _reload
from tests.test_meta_light_hierarchy import Scene, _lamp, make_scene


async def _settle(hass: HomeAssistant, rounds: int = 8) -> None:
    """Let event-driven work run without waiting for a gated service call."""
    for _ in range(rounds):
        await asyncio.sleep(0.01)


def _targets(call: ServiceCall) -> list[str]:
    raw = call.data.get("entity_id")
    return [raw] if isinstance(raw, str) else list(raw or [])


class Gate:
    """Holds the calls of one light service that target one lamp until released."""

    def __init__(self, hass: HomeAssistant, service: str, lamp: str) -> None:
        """Replace the service by a wrapper around the real one."""
        self.started = 0
        self.release = asyncio.Event()
        original = hass.services.async_services_internal()["light"][service]

        async def handler(call: ServiceCall) -> None:
            if lamp in _targets(call):
                self.started += 1
                await self.release.wait()
            await hass.async_run_hass_job(original.job, call)

        hass.services.async_register("light", service, handler, schema=original.schema)


def fail_service(hass: HomeAssistant, service: str, lamp: str) -> None:
    """Make every call of the service that targets the lamp fail."""
    original = hass.services.async_services_internal()["light"][service]

    async def handler(call: ServiceCall) -> None:
        if lamp in _targets(call):
            raise HomeAssistantError("device offline")
        await hass.async_run_hass_job(original.job, call)

    hass.services.async_register("light", service, handler, schema=original.schema)


def _set(hass: HomeAssistant, entity_id: str, state: str, **attrs: Any) -> None:
    hass.states.async_set(entity_id, state, attrs)


def _order(scene: Scene, name: str) -> list[str]:
    """Return the services sent to one lamp, in the order they were sent."""
    return [svc for svc, targets in scene.calls if scene.lamps[name] in targets]


async def test_a1_slow_area_call_is_never_overtaken_by_a_contradicting_meta_call(
    hass,
) -> None:
    """A running ON of an Area keeps the Meta OFF back for as long as it runs, however long."""
    scene = await make_scene(hass, floor_off=["sleep"])
    gate = Gate(hass, "turn_on", scene.lamps["hall"])
    _set(hass, scene.motion["hall"], STATE_ON, device_class="motion")
    await _settle(hass)
    assert gate.started == 1
    _set(hass, "input_boolean.sleep_hall", STATE_ON)
    await _settle(hass)
    # There is no timer: waiting longer never frees the lamp for a contradicting call.
    await asyncio.sleep(0.5)
    assert scene.sent("turn_off", "hall") == 0
    assert scene.trace(scene.floor_id, "call_in_flight")  # type: ignore[attr-defined]
    gate.release.set()
    await hass.async_block_till_done()
    # The current decision is judged again once the call ended: the Floor claim wins.
    assert _order(scene, "hall") == ["turn_on", "turn_off"]
    assert not scene.on("hall")


async def test_a2_a_claim_that_ends_while_waiting_sends_nothing(hass) -> None:
    """The planned OFF is dropped when its claim ends before the running call does."""
    scene = await make_scene(hass, floor_off=["sleep"])
    gate = Gate(hass, "turn_on", scene.lamps["hall"])
    _set(hass, scene.motion["hall"], STATE_ON, device_class="motion")
    await _settle(hass)
    _set(hass, "input_boolean.sleep_hall", STATE_ON)
    await _settle(hass)
    _set(hass, "input_boolean.sleep_hall", STATE_OFF)
    await _settle(hass)
    gate.release.set()
    await hass.async_block_till_done()
    assert scene.sent("turn_off", "hall") == 0
    assert scene.on("hall")
    assert scene.lamps["hall"] not in hass.data[_META_CONTROL].holders()


async def test_a3_other_lamps_are_switched_while_one_lamp_is_blocked(hass) -> None:
    """A busy lamp is held back alone; unaffected lamps follow the claim at once."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await _lamp(hass, scene.lamps["office"], True)
    gate = Gate(hass, "turn_on", scene.lamps["hall"])
    scene.calls.clear()
    _set(hass, scene.motion["hall"], STATE_ON, device_class="motion")
    await _settle(hass)
    _set(hass, "input_boolean.sleep_hall", STATE_ON)
    await _settle(hass)
    assert not scene.on("office")
    assert scene.sent("turn_off", "office") == 1
    assert scene.sent("turn_off", "hall") == 0
    gate.release.set()
    await hass.async_block_till_done()
    assert scene.sent("turn_off", "hall") == 1
    assert not scene.on("hall")


@pytest.mark.parametrize("claim_first", [True, False])
async def test_a4_same_cycle_events_in_either_order_never_contradict(
    hass, claim_first: bool
) -> None:
    """Meta claim and Area decision arrive in one event-loop cycle, in both orders."""
    scene = await make_scene(hass, floor_off=["sleep"])
    scene.calls.clear()
    if claim_first:
        _set(hass, "input_boolean.sleep_hall", STATE_ON)
        _set(hass, scene.motion["hall"], STATE_ON, device_class="motion")
    else:
        _set(hass, scene.motion["hall"], STATE_ON, device_class="motion")
        _set(hass, "input_boolean.sleep_hall", STATE_ON)
    await hass.async_block_till_done()
    assert not scene.on("hall")
    order = _order(scene, "hall")
    # Never an OFF followed by an ON: that would be the Area overriding the claim.
    assert "turn_off" not in order or order.index("turn_off") >= (
        order.index("turn_on") if "turn_on" in order else 0
    )
    assert order.count("turn_off") <= 1
    assert order[-1:] in ([], ["turn_off"])


async def _two_level_scene(hass: HomeAssistant, **kwargs: Any) -> Scene:
    """Floor claim from one sleeping Area, Global claim only when both Areas sleep."""
    return await make_scene(hass, global_mode="all", **kwargs)


async def test_b1_floor_on_to_global_on_transfers_without_a_new_call(hass) -> None:
    """The same wish under a new holder is a new claim but needs no service call."""
    scene = await _two_level_scene(hass, floor_on=["sleep"], global_on=["sleep"])
    await scene.sleep("hall")
    control = hass.data[_META_CONTROL]
    assert scene.on("hall") and scene.on("office")
    assert {w.owner for w in control.holders().values()} == {scene.floor_id}  # type: ignore[attr-defined]
    scene.calls.clear()
    await scene.sleep("office")
    assert {w.owner for w in control.holders().values()} == {"global"}
    assert scene.calls == []
    assert scene.trace("global", "claim_transferred")
    # A later change belongs to the new holder: Global ends, the Floor takes over again.
    await scene.sleep("office", False)
    assert {w.owner for w in control.holders().values()} == {scene.floor_id}  # type: ignore[attr-defined]
    assert scene.calls == []


async def test_b2_floor_on_to_global_off_global_wins(hass) -> None:
    """The higher OFF replaces the Floor ON; the Floor claim creates no contradicting call."""
    scene = await _two_level_scene(hass, floor_on=["sleep"], global_off=["sleep"])
    await scene.sleep("hall")
    assert scene.on("hall") and scene.on("office")
    scene.calls.clear()
    await scene.sleep("office")
    assert not scene.on("hall") and not scene.on("office")
    assert [svc for svc, _ in scene.calls] == ["turn_off"]
    assert scene.trace("global", "claim_transferred")


async def test_b3_global_release_judges_the_floor_again(hass) -> None:
    """A Floor ON that waited behind Global OFF is re-derived, never replayed."""
    scene = await make_scene(hass, floor_on=["sleep"], global_off=["dark"])
    await scene.sleep("hall")
    assert not scene.on("hall") and not scene.on("office")
    # Phase 1: the Floor wish is still valid when Global lets go: it switches on.
    scene.calls.clear()
    await _lux_bright(hass)
    assert scene.on("hall") and scene.on("office")
    assert [svc for svc, _ in scene.calls] == ["turn_on"]


async def test_b3_a_wish_that_ended_meanwhile_is_not_replayed(hass) -> None:
    """The Floor wish ended while Global held the lamps: nothing is switched on later."""
    scene = await make_scene(hass, floor_on=["sleep"], global_off=["dark"])
    await scene.sleep("hall")
    await scene.sleep("hall", False)
    scene.calls.clear()
    await _lux_bright(hass)
    assert scene.sent("turn_on", "hall") == 0
    assert scene.sent("turn_on", "office") == 0
    assert not scene.on("hall")


async def _lux_bright(hass: HomeAssistant) -> None:
    from tests.test_global_entry_lifecycle import BRIGHT_LUX, _lux

    await _lux(hass, BRIGHT_LUX)


async def test_b4_failure_does_not_block_other_lamps_or_the_next_holder(hass) -> None:
    """A failing device is tried once per claim; the next holder gets its own single try."""
    scene = await _two_level_scene(hass, floor_off=["sleep"], global_off=["sleep"])
    await _lamp(hass, scene.lamps["hall"], True)
    await _lamp(hass, scene.lamps["office"], True)
    fail_service(hass, "turn_off", scene.lamps["hall"])
    scene.calls.clear()
    await scene.sleep("hall")
    # The list failed; the other lamp was still switched on its own.
    assert not scene.on("office")
    assert scene.on("hall")
    assert scene.sent("turn_off", "hall") == 2  # the list, then the lamp alone
    assert scene.trace(scene.floor_id, "action_failed")  # type: ignore[attr-defined]
    await scene.sleep("hall", False)
    await scene.sleep("hall")
    after_same_claim = scene.sent("turn_off", "hall")
    assert after_same_claim >= 2
    scene.calls.clear()
    await scene.sleep("office")  # Global takes the lamps over: a new lifecycle
    assert scene.sent("turn_off", "hall") == 1
    await scene.sleep("office", False)
    await scene.sleep("office")
    # Bounded: one more try per new claim, never a loop.
    assert scene.sent("turn_off", "hall") <= 3


async def test_b5_reload_during_a_blocked_meta_call_leaves_nothing_behind(hass) -> None:
    """The old task ends, its late answer is dropped and no old command runs afterwards."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await _lamp(hass, scene.lamps["hall"], True)
    gate = Gate(hass, "turn_off", scene.lamps["hall"])
    scene.calls.clear()
    _set(hass, "input_boolean.sleep_hall", STATE_ON)
    await _settle(hass)
    assert gate.started == 1
    _set(hass, "input_boolean.sleep_hall", STATE_OFF)
    await _settle(hass)
    await _reload(hass, scene.entry)
    gate.release.set()
    await hass.async_block_till_done()
    assert scene.sent("turn_off", "hall") == 1
    control = hass.data[_META_CONTROL]
    assert control.holders() == {}
    assert control._task is None or control._task.done()
