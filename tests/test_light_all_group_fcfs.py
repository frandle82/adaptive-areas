"""First come, first served on the ALL group path, with shared lamps and failed setups.

Two Areas share one physical lamp. Every group has its parent ALL group; user calls on it
and the automatic calls it makes are the path that the runtime migration must not change.
The expectations were measured on `main` before the migration and are the same afterwards:
the executed service calls are checked, never internals. Real Home Assistant, config
entries and service events; no sleeps.
"""

from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant

import custom_components.adaptive_areas as integration
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.light import _active_groups, lamp_priority
from tests import test_light_coordination_regression as regression
from tests import test_light_ownership_runtime as rt
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

LIGHT = rt.LIGHT


def _user(service: str, target: str, **data):
    async def step(hass: HomeAssistant) -> None:
        await hass.services.async_call(
            "light",
            service,
            {ATTR_ENTITY_ID: target, **data},
            blocking=True,
            context=Context(user_id=regression.PROBE_USER[0]),
        )

    return step


def _calls(events: list[dict], *, user: bool, service: str) -> list[list[str]]:
    """Targets of the light calls of one kind, in order."""
    return [
        e["targets"] for e in events if e["user"] is user and e["service"] == service
    ]


async def test_the_first_area_to_switch_on_wins_and_the_last_to_leave_switches_off(
    hass: HomeAssistant,
) -> None:
    """A switches the lamp on, B waits without a call, the lamp goes off with the last one."""
    per = await rt._run(
        hass,
        rt._shared(),
        [rt._dark, rt._occupy("a"), rt._occupy("b"), rt._free("a"), rt._free("b")],
    )
    ons = [_calls(step, user=False, service="turn_on") for step in per]
    offs = [_calls(step, user=False, service="turn_off") for step in per]
    assert ons[1] == [[rt.OVERHEAD], [LIGHT]]
    assert ons[2] == [] and offs[2] == [], "B arrives second: no call"
    assert offs[3] == [], "A leaves, B still needs the lamp"
    assert offs[4] == [[LIGHT]], "the last Area switches the lamp off"


async def test_the_waiting_area_takes_over_only_when_the_owner_leaves(
    hass: HomeAssistant,
) -> None:
    """B arrives later; A leaves first: the lamp stays on, then B's leaving ends it."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._free("a"),
            rt._expect(STATE_ON, a=False, b=False),
            rt._free("b"),
            rt._expect(STATE_OFF, a=False, b=False),
        ],
    )
    assert [_calls(p, user=False, service="turn_off") for p in per][3] == []


async def test_user_calls_on_the_all_group_are_manual_for_every_area_with_the_lamp(
    hass: HomeAssistant,
) -> None:
    """Manual OFF and ON on the ALL group start overrides; a brightness change does not."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._expect(STATE_ON, a=False, b=False),
            _user("turn_on", LIGHT, brightness=100),
            rt._expect(STATE_ON, a=False, b=False),
            _user("turn_off", rt.KITCHEN_ALL),
            rt._expect(STATE_OFF, a=True, b=True),
            _user("turn_on", rt.KITCHEN_ALL),
            rt._expect(STATE_ON, a=True, b=True),
        ],
    )
    assert _calls(per[6], user=False, service="turn_off") == []
    assert _calls(per[8], user=False, service="turn_on") == []
    assert _calls(per[4], user=False, service="turn_on") == []


async def test_a_manual_off_is_not_undone_by_later_presence_changes(
    hass: HomeAssistant,
) -> None:
    """While the override is active no automatic call touches the lamp."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _user("turn_off", rt.KITCHEN_ALL),
            rt._free("b"),
            rt._occupy("b"),
            rt._expect(STATE_OFF, a=True),
        ],
    )
    for step in per[4:6]:
        assert _calls(step, user=False, service="turn_on") == []


@pytest.mark.parametrize("reloaded", ["a", "b"])
async def test_reload_of_one_area_keeps_the_shared_lamp_and_makes_no_extra_call(
    hass: HomeAssistant, reloaded: str
) -> None:
    """Reloading either Area while both are occupied neither flickers nor re-claims."""
    entries = rt._shared()

    async def _reload(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entries[reloaded].entry_id)
        await hass_.async_block_till_done()
        await rt._enable(hass_, rt.AREA[reloaded].value)

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _reload,
            rt._expect(STATE_ON, a=False, b=False),
        ],
    )
    assert LIGHT not in {
        t
        for e in per[3]
        if not e["user"] and e["service"] == "turn_off"
        for t in e["targets"]
    }


async def test_a_failed_setup_after_the_groups_were_added_leaves_no_claim(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B's reload fails after its light groups were registered: its claim and groups go."""
    entries = rt._shared()

    async def _failing_reload_of_b(hass_: HomeAssistant) -> None:
        def failing(*args, **kwargs):
            raise OSError("injected final step failure")

        with monkeypatch.context() as patch:
            patch.setattr(integration, "_remove_orphaned_area_devices", failing)
            assert not await hass_.config_entries.async_reload(entries["b"].entry_id)
        await hass_.async_block_till_done()
        assert all(
            group.area.id != rt.AREA["b"].value for group in _active_groups(hass_)
        ), "no light group of the failed Area stays active"
        assert lamp_priority(hass_).claim(LIGHT) is not None
        assert rt.LIVING_OVERHEAD not in {
            s.entity_id
            for s in hass_.states.async_all("light")
            if s.state != "unavailable"
        }

    async def _restore_b(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entries["b"].entry_id)
        await hass_.async_block_till_done()
        await rt._enable(hass_, rt.AREA["b"].value)

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            _failing_reload_of_b,
            rt._free("a"),
            rt._expect(STATE_OFF, a=False),
            _restore_b,
        ],
    )
    assert _calls(per[3], user=False, service="turn_off") == [
        [rt.KITCHEN_ALL],
        [LIGHT],
    ], "A is the only owner: it switches the lamp off, B's failed setup holds nothing"
    assert lamp_priority(hass).claim(LIGHT) is None


async def test_a_failed_setup_of_the_first_area_leaves_the_lamp_to_the_second(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A's setup fails at initialisation; B alone owns the shared lamp afterwards."""
    entries = rt._shared()

    async def _fail_a(hass_: HomeAssistant) -> None:
        real = AdaptiveArea.initialize

        async def failing(self, *args, **kwargs):
            if self.id == rt.AREA["a"].value:
                raise RuntimeError("injected initialize failure")
            return await real(self, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(AdaptiveArea, "initialize", failing)
            assert not await hass_.config_entries.async_reload(entries["a"].entry_id)
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("b"),
            _fail_a,
            rt._expect(STATE_ON, b=False),
            rt._free("b"),
            rt._expect(STATE_OFF, b=False),
            lambda h: rt._enable(h, rt.AREA["a"].value),
        ][:6]
        + [_restore(entries["a"])],
    )
    assert _calls(per[4], user=False, service="turn_off")[-1] == [LIGHT]
    assert lamp_priority(hass).claim(LIGHT) is None


def _restore(entry):
    async def step(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entry.entry_id)
        await hass_.async_block_till_done()

    return step
