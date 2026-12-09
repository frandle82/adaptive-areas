"""Energy baselines of a Meta Area for sources that are known but not yet readable.

Two situations look alike and must stay apart:

* a source that is new to the Meta Area: its current reading is only a baseline;
* a source the aggregate already counted (stored baseline) that has no state yet when
  the aggregate is built: its stored baseline belongs to it and must survive.
"""

from datetime import timedelta

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.area_config import async_update_area
from tests.test_area_data_generations import FEATURES

from tests.test_area_lifecycle import _house
from tests.test_global_entry_lifecycle import _reload
from tests.test_meta_energy_late_source import META, _meter, _two_areas


async def _counting_house(hass: HomeAssistant):
    entry, area_a, _lamp = await _house(hass)
    await _two_areas(hass, area_a)
    for meter in ("sensor.meter_a", "sensor.meter_c"):
        _meter(hass, meter, 5)
    await hass.async_block_till_done()
    assert float(hass.states.get(META).state) == 10
    return entry


async def test_a_new_source_is_only_a_baseline(hass: HomeAssistant) -> None:
    """A meter new to the Meta Area adds nothing for what it consumed before."""
    entry = await _counting_house(hass)
    _meter(hass, "sensor.meter_c", 5)
    await hass.async_block_till_done()
    await _reload(hass, entry)
    assert float(hass.states.get(META).state) == 10
    _meter(hass, "sensor.meter_c", 6)
    await hass.async_block_till_done()
    assert float(hass.states.get(META).state) == 11


async def test_member_keeps_a_stored_baseline_of_a_source_that_starts_late(
    hass: HomeAssistant,
) -> None:
    """Restart: the meter integration loads after Adaptive Areas (member level)."""
    from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
    from homeassistant.helpers.storage import Store

    from tests.const import DEFAULT_MOCK_AREA
    from tests.helpers import init_integration, setup_mock_entities
    from tests.test_energy_aggregate_unit import (
        AGGREGATE,
        SLUG,
        _entry,
        _flush_store,
        _meter,
        _total,
    )

    # Stored by an earlier run: total 10 kWh, the meter stood at 5 kWh.
    await Store(hass, 1, f"energy_aggregate.{SLUG}").async_save(
        {
            "total": 10.0,
            "sources": {
                "sensor.plug_a": {"last_value_kwh": 5.0},
                "sensor.plug_b": {"last_value_kwh": 5.0},
            },
        }
    )
    # plug_a is readable at start, plug_b only after the setup.
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {DEFAULT_MOCK_AREA: [_meter("plug_a", 5, "kWh")]},
    )
    await init_integration(hass, [_entry()])
    assert _total(hass)[0] == 10
    await _flush_store(hass)  # the delayed save after the restore
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {DEFAULT_MOCK_AREA: [_meter("plug_b", 8, "kWh")]},
    )
    await hass.async_block_till_done()
    # plug_b consumed 3 kWh since the stored 5 kWh.
    assert float(hass.states.get(AGGREGATE).state) == 13


# --- Area level: stored baselines of sources that are not readable (yet) ---

AREA_TOTAL = "sensor.adaptive_areas_aggregates_hall_aggregate_energy"


def _source(hass: HomeAssistant, area_id: str, name: str) -> str:
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "sensor",
        "test",
        name,
        suggested_object_id=name,
        original_device_class=SensorDeviceClass.ENERGY,
    )
    registry.async_update_entity(entry.entity_id, area_id=area_id)
    return entry.entity_id


def _read(hass: HomeAssistant, entity_id: str, value: float | str) -> None:
    hass.states.async_set(
        entity_id,
        str(value),
        {
            "device_class": "energy",
            "unit_of_measurement": "kWh",
            "state_class": "total_increasing",
        },
    )


async def _cycle(hass: HomeAssistant, freezer) -> None:
    """One save cycle: the delayed save runs."""
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _stored(hass: HomeAssistant, area_id: str) -> dict:
    return await Store(hass, 1, f"energy_aggregate.{area_id}").async_load()


async def _area_with_stored(hass: HomeAssistant, readable: dict[str, float], stored):
    """Build an Area whose store an earlier run wrote; `readable` have a state."""
    entry, area_id, _lamp = await _house(hass)
    names = {name: _source(hass, area_id, name) for name in stored}
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {
            "total": 10.0,
            "sources": {
                names[name]: {"last_value_kwh": value} for name, value in stored.items()
            },
        }
    )
    for name, value in readable.items():
        _read(hass, names[name], value)
    assert not await async_update_area(hass, area_id, {"features": FEATURES})
    await hass.async_block_till_done()
    return entry, area_id, names


async def test_a_source_that_stays_unavailable_keeps_its_baseline(
    hass: HomeAssistant, freezer
) -> None:
    """Unavailable through several save cycles, then back: 5 -> 8 counts 3."""
    _entry, area_id, names = await _area_with_stored(
        hass, {"a": 5}, {"a": 5.0, "b": 5.0}
    )
    _read(hass, names["b"], "unavailable")
    await hass.async_block_till_done()
    for _ in range(3):
        await _cycle(hass, freezer)
    assert (await _stored(hass, area_id))["sources"][names["b"]][
        "last_value_kwh"
    ] == 5.0
    _read(hass, names["b"], 8)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 13


async def test_two_sources_become_readable_at_different_times(
    hass: HomeAssistant, freezer
) -> None:
    """Both stored at 5 kWh, neither readable at start; they return at 6 and 9."""
    _entry, area_id, names = await _area_with_stored(
        hass, {"a": 5}, {"a": 5.0, "b": 5.0, "c": 5.0}
    )
    await _cycle(hass, freezer)
    _read(hass, names["b"], 6)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 11
    await _cycle(hass, freezer)
    _read(hass, names["c"], 9)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 15
    assert set((await _stored(hass, area_id))["sources"]) == set(names.values())


async def test_pending_baselines_survive_a_reload(hass: HomeAssistant, freezer) -> None:
    """A reload before the source is readable keeps its stored baseline."""
    entry, area_id, names = await _area_with_stored(
        hass, {"a": 5}, {"a": 5.0, "b": 5.0}
    )
    await _cycle(hass, freezer)
    await _reload(hass, entry)
    await _cycle(hass, freezer)
    _read(hass, names["b"], 8)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 13


async def test_a_deleted_source_is_forgotten_and_a_new_one_is_a_baseline(
    hass: HomeAssistant, freezer
) -> None:
    """Registry removal is proof: the total stays, a re-added meter starts anew."""
    _entry, area_id, names = await _area_with_stored(
        hass, {"a": 5, "b": 5}, {"a": 5.0, "b": 5.0}
    )
    er.async_get(hass).async_remove(names["b"])
    await hass.async_block_till_done()
    await _cycle(hass, freezer)
    assert names["b"] not in (await _stored(hass, area_id))["sources"]
    assert float(hass.states.get(AREA_TOTAL).state) == 10
    # The meter is back with a far higher reading: only a baseline.
    again = _source(hass, area_id, "b")
    _read(hass, again, 500)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 10
    _read(hass, again, 501)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 11


async def test_a_source_moved_to_another_area_is_forgotten(
    hass: HomeAssistant, freezer
) -> None:
    """The registry entry now lies elsewhere: no baseline is kept for it."""
    _entry, area_id, names = await _area_with_stored(
        hass, {"a": 5, "b": 5}, {"a": 5.0, "b": 5.0}
    )
    er.async_get(hass).async_update_entity(names["b"], area_id=None)
    await hass.async_block_till_done()
    await _cycle(hass, freezer)
    assert names["b"] not in (await _stored(hass, area_id))["sources"]
    assert float(hass.states.get(AREA_TOTAL).state) == 10


# --- Source identity: the registry ID tells a renamed source from a reused entity ID


async def _area_with_identities(hass: HomeAssistant, sources: dict[str, dict]):
    """Build an Area; `sources` maps a name to its stored data (id: "own" or text)."""
    entry, area_id, _lamp = await _house(hass)
    registry = er.async_get(hass)
    names, stored = {}, {}
    for name, data in sources.items():
        names[name] = _source(hass, area_id, name)
        identity = data.get("id")
        if identity == "own":
            identity = registry.async_get(names[name]).id
        key = data.get("as", names[name])
        stored[key] = {"last_value_kwh": data["kwh"]}
        if identity:
            stored[key]["registry_id"] = identity
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {"total": 10.0, "sources": stored}
    )
    return entry, area_id, names


async def _enable(hass: HomeAssistant, area_id: str) -> None:
    assert not await async_update_area(hass, area_id, {"features": FEATURES})
    await hass.async_block_till_done()


async def test_a_renamed_entity_keeps_its_baseline(
    hass: HomeAssistant, freezer
) -> None:
    """Same registry ID under a new entity ID: no gap, no new baseline."""
    _entry, area_id, names = await _area_with_identities(
        hass, {"a": {"kwh": 5, "id": "own"}, "b": {"kwh": 5, "id": "own"}}
    )
    for name in names:
        _read(hass, names[name], 5)
    await _enable(hass, area_id)
    assert float(hass.states.get(AREA_TOTAL).state) == 10
    registry = er.async_get(hass)
    registry.async_update_entity(names["b"], new_entity_id="sensor.b_renamed")
    # A real entity moves its state itself; these test states are set by hand.
    hass.states.async_remove(names["b"])
    await hass.async_block_till_done()
    _read(hass, "sensor.b_renamed", 8)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 13
    attributes = hass.states.get(AREA_TOTAL).attributes
    assert (attributes["source_count"], attributes["tracked_source_count"]) == (2, 2)
    await _cycle(hass, freezer)
    assert set((await _stored(hass, area_id))["sources"]) == {
        names["a"],
        "sensor.b_renamed",
    }


async def test_a_rename_while_stopped_is_recognised_at_start(
    hass: HomeAssistant,
) -> None:
    """The store knows the source under its old entity ID."""
    _entry, area_id, names = await _area_with_identities(
        hass,
        {
            "a": {"kwh": 5, "id": "own"},
            "b": {"kwh": 5, "id": "own", "as": "sensor.b_before"},
        },
    )
    _read(hass, names["a"], 5)
    _read(hass, names["b"], 8)
    await _enable(hass, area_id)
    assert float(hass.states.get(AREA_TOTAL).state) == 13
    assert hass.states.get(AREA_TOTAL).attributes["source_identity_changes"] == 0


async def test_a_reused_entity_id_does_not_inherit_the_baseline(
    hass: HomeAssistant,
) -> None:
    """Another registry entry under a known entity ID is a new source."""
    _entry, area_id, names = await _area_with_identities(
        hass,
        {"a": {"kwh": 5, "id": "own"}, "b": {"kwh": 5, "id": "another-source"}},
    )
    _read(hass, names["a"], 5)
    _read(hass, names["b"], 500)
    await _enable(hass, area_id)
    assert float(hass.states.get(AREA_TOTAL).state) == 10
    assert hass.states.get(AREA_TOTAL).attributes["source_identity_changes"] == 1
    _read(hass, names["b"], 501)
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 11


async def test_a_reading_without_identity_is_kept_and_stamped(
    hass: HomeAssistant, freezer
) -> None:
    """Files written before the identity existed: baseline kept, identity added."""
    _entry, area_id, names = await _area_with_identities(
        hass, {"a": {"kwh": 5}, "b": {"kwh": 5}}
    )
    _read(hass, names["a"], 5)
    _read(hass, names["b"], 8)
    await _enable(hass, area_id)
    assert float(hass.states.get(AREA_TOTAL).state) == 13
    await _cycle(hass, freezer)
    registry = er.async_get(hass)
    stored = (await _stored(hass, area_id))["sources"]
    for entity_id in names.values():
        assert stored[entity_id]["registry_id"] == registry.async_get(entity_id).id


async def test_an_unresolvable_registry_entry_changes_nothing(
    hass: HomeAssistant, freezer
) -> None:
    """No entry (yet) for a stored source: the reading stays, nothing is guessed."""
    _entry, area_id, names = await _area_with_identities(
        hass, {"a": {"kwh": 5, "id": "own"}}
    )
    ghost = {"last_value_kwh": 5.0, "registry_id": "not-in-the-registry"}
    store = await _stored(hass, area_id)
    store["sources"]["sensor.ghost"] = ghost
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(store)
    _read(hass, names["a"], 5)
    await _enable(hass, area_id)
    await _cycle(hass, freezer)
    assert (await _stored(hass, area_id))["sources"]["sensor.ghost"] == ghost


async def test_an_explicit_source_without_registry_entry_keeps_its_baseline(
    hass: HomeAssistant, freezer
) -> None:
    """A template-like entity (state only) is identified by its entity ID."""
    entry, area_id, _lamp = await _house(hass)
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {"total": 10.0, "sources": {"sensor.template_meter": {"last_value_kwh": 5.0}}}
    )
    _read(hass, "sensor.template_meter", 8)
    assert not await async_update_area(
        hass,
        area_id,
        {"include_entities": ["sensor.template_meter"], "features": FEATURES},
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(AREA_TOTAL).state) == 13
    await _cycle(hass, freezer)
    source = (await _stored(hass, area_id))["sources"]["sensor.template_meter"]
    assert source == {"last_value_kwh": 8.0}
    await _reload(hass, entry)
    assert float(hass.states.get(AREA_TOTAL).state) == 13
