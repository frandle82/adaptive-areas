"""Effective Home Assistant Area of entities in every automatically evaluated domain.

An entity's own Area wins over its device's Area; without one it inherits the device's
Area; without both it belongs to no Area. Explicit user selections stay valid for
entities of any Area. Real Home Assistant, real registries, a real GlobalEntry with two
regular Areas on one floor and the Meta Areas that aggregate them.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.components.fan import FanEntityFeature
from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_CALL_SERVICE, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.adaptive_areas import _eligible_primary_sources
from custom_components.adaptive_areas.area_config import validate_area_options
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.area import (
    generated_entities_for_area,
    get_runtime_areas_for_entry,
)
from custom_components.adaptive_areas.helpers.sources import (
    area_entity_ids,
    area_registry_entries,
    configured_entity_usable,
    entity_area_id,
)
from custom_components.adaptive_areas.switch import _build_switch_groups

FLOOR_ID = "ground"

# One physical device per role; every device is assigned to the living room, and the
# "moved" entity of each domain is overridden to the hallway.
_DOMAINS = {
    "light": {"supported_color_modes": ["onoff"]},
    "fan": {
        "supported_features": int(FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF)
    },
    "cover": {},
    "media_player": {},
    "switch": {},
    "binary_sensor": {"device_class": "motion"},
    "sensor": {"device_class": "temperature", "unit_of_measurement": "°C"},
}


def _device(hass: HomeAssistant, name: str, area_id: str | None) -> str:
    """Create a device of a foreign integration, optionally in an Area."""
    source = MockConfigEntry(domain="test", title=name)
    source.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=source.entry_id, identifiers={("test", name)}, name=name
    )
    if area_id is not None:
        registry.async_update_device(device.id, area_id=area_id)
    return device.id


def _entity(
    hass: HomeAssistant,
    domain: str,
    name: str,
    *,
    device_id: str | None = None,
    area_id: str | None = None,
    state: str = STATE_OFF,
    **attributes,
) -> str:
    """Register one entity and publish its state."""
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        domain,
        "test",
        name,
        suggested_object_id=name,
        original_name=name,
        device_id=device_id,
        original_device_class=attributes.get("device_class"),
        unit_of_measurement=attributes.get("unit_of_measurement"),
    )
    if area_id is not None:
        registry.async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, state, attributes)
    return entry.entity_id


def _area_config(area_id: str, name: str, **options) -> dict:
    features = {
        "aggregates": {"aggregates_min_entities": 1},
        "fan_groups": {},
        "cover_groups": {},
        "media_player_groups": {},
        **options.pop("features", {}),
    }
    config, errors = validate_area_options(
        {"type": "interior"}, {"features": features, **options}
    )
    assert config is not None, errors
    return {**config, "id": area_id, "name": name}


def _meta_config(meta_id: str, name: str) -> dict:
    config, errors = validate_area_options(
        {"type": "meta"}, {"features": {"aggregates": {"aggregates_min_entities": 1}}}
    )
    assert config is not None, errors
    return {**config, "id": meta_id, "name": name, "type": "meta"}


class Home:
    """Two regular Areas on one floor plus the floor and global Meta Areas."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create the floor, both Areas and one device with two entities per domain."""
        self.hass = hass
        floor = fr.async_get(hass).async_create("Ground")
        assert floor.floor_id == FLOOR_ID
        areas = ar.async_get(hass)
        self.living = areas.async_create("Living", floor_id=floor.floor_id).id
        self.hall = areas.async_create("Hall", floor_id=floor.floor_id).id
        self.device = _device(hass, "combo", self.living)
        # Every domain: one entity that inherits the device Area, one overridden.
        self.stays: dict[str, str] = {}
        self.moved: dict[str, str] = {}
        for domain, attributes in _DOMAINS.items():
            state = "20" if domain == "sensor" else STATE_OFF
            self.stays[domain] = _entity(
                hass,
                domain,
                f"stays_{domain}",
                device_id=self.device,
                state=state,
                **attributes,
            )
            self.moved[domain] = _entity(
                hass,
                domain,
                f"moved_{domain}",
                device_id=self.device,
                area_id=self.hall,
                state=state,
                **attributes,
            )
        self.entry: MockConfigEntry | None = None
        self.calls: list[tuple[str, str, list[str]]] = []

    async def setup(
        self,
        living: dict | None = None,
        hall: dict | None = None,
        living_config: dict | None = None,
    ):
        """Set up the GlobalEntry and record service calls."""
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=GLOBAL_ENTRY_UNIQUE_ID,
            version=AdaptiveConfigEntryVersion.MAJOR,
            minor_version=AdaptiveConfigEntryVersion.MINOR,
            data={CONF_GLOBAL_ENTRY: True},
            options={
                CONF_GLOBAL_OPTIONS: {},
                CONF_AREAS: {
                    self.living: living_config
                    or _area_config(self.living, "Living", **(living or {})),
                    self.hall: _area_config(self.hall, "Hall", **(hall or {})),
                    FLOOR_ID: _meta_config(FLOOR_ID, "Ground"),
                    "global": _meta_config("global", "Global"),
                },
            },
        )
        self.entry.add_to_hass(self.hass)
        assert await async_setup_component(self.hass, DOMAIN, {})
        await self.settle()
        assert self.entry.state is ConfigEntryState.LOADED

        @callback
        def _record(event) -> None:
            raw = event.data.get("service_data", {}).get("entity_id")
            targets = [raw] if isinstance(raw, str) else list(raw or [])
            self.calls.append(
                (event.data["domain"], event.data["service"], sorted(targets))
            )

        self.hass.bus.async_listen(EVENT_CALL_SERVICE, _record)
        return self

    async def settle(self) -> None:
        """Run the debounced registry reload and aggregate refreshes."""
        await self.hass.async_block_till_done()
        for _ in range(3):
            async_fire_time_changed(self.hass, dt_util.utcnow() + timedelta(seconds=60))
            await self.hass.async_block_till_done()

    def area(self, area_id: str):
        """Return the current runtime Area."""
        assert self.entry is not None
        return next(
            area
            for area in get_runtime_areas_for_entry(self.hass, self.entry)
            if area.id == area_id
        )

    def loaded(self, area_id: str, domain: str) -> set[str]:
        """Return the entities an Area loaded for one domain."""
        return {
            item["entity_id"] for item in self.area(area_id).entities.get(domain, [])
        }

    def generated(self, area_id: str, domain: str, marker: str) -> list[str]:
        """Return the live generated entities of one Area with a unique ID marker."""
        return [
            entity.entity_id
            for entity in generated_entities_for_area(self.hass, self.area(area_id))
            if entity.domain == domain
            and marker in entity.unique_id
            and (state := self.hass.states.get(entity.entity_id)) is not None
            and not state.attributes.get("restored")
        ]

    def members(self, area_id: str, domain: str, marker: str) -> set[str]:
        """Return the member list of the one generated group or aggregate."""
        found = self.generated(area_id, domain, marker)
        if not found:
            return set()
        assert len(found) == 1, found
        state = self.hass.states.get(found[0])
        assert state is not None
        return set(state.attributes.get("entity_id", []))

    def temperature(self, area_id: str) -> str | None:
        """Return the state of the Area's temperature aggregate."""
        found = self.generated(area_id, "sensor", "aggregate_temperature")
        if not found:
            return None
        assert len(found) == 1, found
        state = self.hass.states.get(found[0])
        assert state is not None
        return state.state


@pytest.fixture(name="home")
async def home_fixture(hass: HomeAssistant):
    """Build the registries; every test sets the entry up itself and unloads it."""
    home = Home(hass)
    yield home
    if home.entry is not None and home.entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(home.entry.entry_id)
        await hass.async_block_till_done()


# Resolution -----------------------------------------------------------------------


async def test_effective_area_precedence_matches_home_assistant(hass, home) -> None:
    """Own Area wins, then the device Area, otherwise no Area."""
    registry = er.async_get(hass)
    loose_device = _device(hass, "loose", None)
    loose = _entity(hass, "sensor", "loose", device_id=loose_device)
    own_only = _entity(hass, "sensor", "own_only", area_id=home.hall)
    bare = _entity(hass, "sensor", "bare")

    expected = {
        home.moved["sensor"]: home.hall,
        home.stays["sensor"]: home.living,
        own_only: home.hall,
        loose: None,
        bare: None,
    }
    for entity_id, area_id in expected.items():
        entry = registry.async_get(entity_id)
        assert entity_area_id(hass, entry) == area_id, entity_id
        # Parity with Home Assistant's own resolution where the core offers it
        # (not available on the oldest supported release).
        if native := getattr(er, "async_get_effective_area_id", None):
            assert native(hass, entry) == area_id, entity_id

    living = [e.entity_id for e in area_registry_entries(hass, home.living)]
    hall = [e.entity_id for e in area_registry_entries(hass, home.hall)]
    assert len(living) == len(set(living))
    assert len(hall) == len(set(hall))
    assert not set(living) & set(hall)
    assert not {loose, bare} & (set(living) | set(hall))


async def test_no_domain_is_counted_in_both_areas(hass, home) -> None:
    """Every domain: the override counts only for its own Area."""
    await home.setup()
    for domain in _DOMAINS:
        assert home.stays[domain] in home.loaded(home.living, domain), domain
        assert home.moved[domain] not in home.loaded(home.living, domain), domain
        assert home.moved[domain] in home.loaded(home.hall, domain), domain
        assert home.stays[domain] not in home.loaded(home.hall, domain), domain
        for area_id, present, absent in (
            (home.living, home.stays, home.moved),
            (home.hall, home.moved, home.stays),
        ):
            ids = area_entity_ids(
                hass,
                home.entry,
                home.area(area_id).config,
                domain=domain,
            )
            assert present[domain] in ids, (area_id, domain)
            assert absent[domain] not in ids, (area_id, domain)


async def test_automatic_groups_use_the_effective_area(hass, home) -> None:
    """Fan, cover and media player groups and their real service calls."""
    await home.setup()
    for domain, marker in (
        ("fan", "fan_groups"),
        ("cover", "cover_group"),
        ("media_player", "media_player_group"),
    ):
        assert home.members(home.living, domain, marker) == {home.stays[domain]}
        assert home.members(home.hall, domain, marker) == {home.moved[domain]}

    (fan_group,) = home.generated(home.living, "fan", "fan_groups")
    await hass.services.async_call(
        "fan", "turn_on", {"entity_id": fan_group}, blocking=True
    )
    await hass.async_block_till_done()
    assert ("fan", "turn_on", [home.stays["fan"]]) in home.calls
    assert not any(
        home.moved["fan"] in targets
        for domain, _, targets in home.calls
        if domain == "fan"
    )


async def test_motion_only_occupies_its_effective_area(hass, home) -> None:
    """An overridden motion sensor never occupies its device's Area."""
    await home.setup()
    living = home.area(home.living)
    hall = home.area(home.hall)
    assert home.moved["binary_sensor"] in hall.get_presence_sensors()
    assert home.moved["binary_sensor"] not in living.get_presence_sensors()

    hass.states.async_set(
        home.moved["binary_sensor"], STATE_ON, {"device_class": "motion"}
    )
    await hass.async_block_till_done()
    assert hass.states.get(hall.area_state_entity_id()).state == STATE_ON
    assert hass.states.get(living.area_state_entity_id()).state == STATE_OFF


async def test_aggregates_and_meta_areas_count_every_entity_once(hass, home) -> None:
    """Area and Meta Area aggregates contain every source exactly once."""
    hass.states.async_set(
        home.moved["sensor"],
        "30",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    await home.setup()
    assert home.members(home.living, "sensor", "aggregate_temperature") == {
        home.stays["sensor"]
    }
    assert home.members(home.hall, "sensor", "aggregate_temperature") == {
        home.moved["sensor"]
    }
    assert float(home.temperature(home.living)) == 20
    assert float(home.temperature(home.hall)) == 30
    child_aggregates = set(
        home.generated(home.living, "sensor", "aggregate_temperature")
        + home.generated(home.hall, "sensor", "aggregate_temperature")
    )
    for meta in (FLOOR_ID, "global"):
        assert home.members(meta, "sensor", "aggregate_temperature") == child_aggregates
        assert float(home.temperature(meta)) == 25


async def test_floor_and_meta_ids_are_not_treated_as_ha_areas(hass, home) -> None:
    """An unconfigured HA Area with a floor's or Meta Area's ID changes nothing."""
    areas = ar.async_get(hass)
    for name in ("Ground", "Global"):
        areas.async_create(name)
    strays = {
        _entity(
            hass,
            "sensor",
            f"stray_{area_id}",
            area_id=area_id,
            state="99",
            device_class=SensorDeviceClass.TEMPERATURE,
            unit_of_measurement="°C",
        )
        for area_id in (FLOOR_ID, "global")
    }
    await home.setup()
    for meta in (FLOOR_ID, "global"):
        members = home.members(meta, "sensor", "aggregate_temperature")
        assert members and not members & strays
        assert float(home.temperature(meta)) == 20


# Manual assignments ----------------------------------------------------------------


async def test_explicit_selections_may_use_entities_of_other_areas(hass, home) -> None:
    """include_entities, notification devices and switch groups stay authoritative."""
    foreign_player = home.moved["media_player"]
    foreign_switch = home.moved["switch"]
    living = {
        "include_entities": [home.moved["binary_sensor"]],
        "features": {
            "area_aware_media_player": {
                "notification_devices": [foreign_player],
                "notification_states": ["occupied"],
            },
        },
    }
    await home.setup(living=living)
    stored = dict(home.entry.options[CONF_AREAS][home.living])

    area = home.area(home.living)
    assert home.moved["binary_sensor"] in area.get_presence_sensors()
    assert home.moved["binary_sensor"] in home.loaded(home.living, "binary_sensor")

    hass.states.async_set(
        home.moved["binary_sensor"], STATE_ON, {"device_class": "motion"}
    )
    await hass.async_block_till_done()
    (player,) = home.generated("global", "media_player", "area_aware_media_player")
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": player,
            "media_content_type": "music",
            "media_content_id": "ding",
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    assert ("media_player", "play_media", [foreign_player]) in home.calls
    assert foreign_switch not in home.loaded(home.living, "switch")
    assert home.entry.options[CONF_AREAS][home.living] == stored


async def test_stored_switch_group_switches_a_switch_of_another_area(
    hass, home
) -> None:
    """A stored switch group is loaded unchanged and really switches its member."""
    switch = home.moved["switch"]
    config = _area_config(home.living, "Living")
    config["features"]["switch_groups"] = {"task_switches": [switch]}
    await home.setup(living_config=config)
    stored = dict(home.entry.options[CONF_AREAS][home.living])

    (group,) = home.generated(home.living, "switch", "task_switches")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": group}, blocking=True
    )
    await hass.async_block_till_done()
    assert ("switch", "turn_on", [switch]) in home.calls
    assert switch not in home.loaded(home.living, "switch")
    assert home.entry.options[CONF_AREAS][home.living] == stored


async def test_dashboard_saved_foreign_lamp_survives_a_move(
    hass, home, hass_ws_client
) -> None:
    """Save through the panel API, move the lamp, wait for the reload, unload."""
    lamp = home.moved["light"]
    await home.setup()
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "adaptive_areas/update_area",
            "area_id": home.living,
            "options": {
                "features": {
                    **home.entry.options[CONF_AREAS][home.living]["features"],
                    "light_groups": {"overhead_lights": [lamp]},
                }
            },
        }
    )
    response = await client.receive_json()
    assert response["success"] and response["result"]["ok"], response
    await home.settle()
    assert home.members(home.living, "light", "overhead_lights") == {lamp}
    assert er.async_get(hass).async_get(lamp).area_id == home.hall
    stored = dict(home.entry.options[CONF_AREAS])

    # The lamp loses its own Area (device Area: living), then moves back.
    for override, effective in ((None, home.living), (home.hall, home.hall)):
        before = home.area(home.living)
        er.async_get(hass).async_update_entity(lamp, area_id=override)
        await home.settle()
        assert home.area(home.living) is not before, "no completed reload"
        _assert_only_in(home, lamp, effective)
        assert home.members(home.living, "light", "overhead_lights") == {lamp}
        assert dict(home.entry.options[CONF_AREAS]) == stored

    (group,) = home.generated(home.living, "light", "overhead_lights")
    home.calls.clear()
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": group}, blocking=True
    )
    await hass.async_block_till_done()
    assert ("light", "turn_on", [lamp]) in home.calls
    assert await hass.config_entries.async_unload(home.entry.entry_id)
    await hass.async_block_till_done()
    assert home.entry.state is ConfigEntryState.NOT_LOADED


# Registry changes at runtime --------------------------------------------------------


def _assert_only_in(home: Home, entity_id: str, area_id: str | None) -> None:
    domain = entity_id.split(".")[0]
    for candidate in (home.living, home.hall):
        assert (entity_id in home.loaded(candidate, domain)) is (candidate == area_id)


async def test_setting_and_removing_an_override_moves_the_entity(hass, home) -> None:
    """Overrides set and removed at runtime move groups and aggregates."""
    await home.setup()
    registry = er.async_get(hass)
    fan = home.stays["fan"]
    sensor = home.stays["sensor"]
    stored = dict(home.entry.options[CONF_AREAS])

    # Setting an override on an entity that inherited the device Area.
    registry.async_update_entity(fan, area_id=home.hall)
    await home.settle()
    _assert_only_in(home, fan, home.hall)
    assert home.members(home.hall, "fan", "fan_groups") == {fan, home.moved["fan"]}
    assert fan not in home.members(home.living, "fan", "fan_groups")

    registry.async_update_entity(sensor, area_id=home.hall)
    await home.settle()
    _assert_only_in(home, sensor, home.hall)
    assert home.members(home.hall, "sensor", "aggregate_temperature") == {
        sensor,
        home.moved["sensor"],
    }
    assert sensor not in home.members(home.living, "sensor", "aggregate_temperature")

    # Removing the override falls back to the device Area.
    registry.async_update_entity(fan, area_id=None)
    await home.settle()
    _assert_only_in(home, fan, home.living)
    assert home.members(home.living, "fan", "fan_groups") == {fan}
    assert home.members(home.hall, "fan", "fan_groups") == {home.moved["fan"]}
    assert dict(home.entry.options[CONF_AREAS]) == stored


async def test_moving_the_device_moves_only_inheriting_entities(hass, home) -> None:
    """A device move takes its inheriting entities with it."""
    await home.setup()
    dr.async_get(hass).async_update_device(home.device, area_id=home.hall)
    await home.settle()
    for domain in _DOMAINS:
        _assert_only_in(home, home.stays[domain], home.hall)
        _assert_only_in(home, home.moved[domain], home.hall)
    assert home.members(home.hall, "fan", "fan_groups") == {
        home.stays["fan"],
        home.moved["fan"],
    }
    presence = home.area(home.living).get_presence_sensors()
    assert home.stays["binary_sensor"] not in presence


async def test_a_moved_motion_sensor_leaves_no_listener_behind(hass, home) -> None:
    """After a move only the new Area reacts to the sensor."""
    await home.setup()
    motion = home.stays["binary_sensor"]
    er.async_get(hass).async_update_entity(motion, area_id=home.hall)
    await home.settle()
    hass.states.async_set(motion, STATE_ON, {"device_class": "motion"})
    await hass.async_block_till_done()
    living = home.area(home.living).area_state_entity_id()
    hall = home.area(home.hall).area_state_entity_id()
    assert hass.states.get(living).state == STATE_OFF
    assert hass.states.get(hall).state == STATE_ON


@pytest.mark.parametrize("change", ["remove", "disable", "rename", "detach"])
async def test_member_changes_are_applied(hass, home, change) -> None:
    """Removing, disabling, renaming and detaching a member updates its group."""
    second = _entity(hass, "fan", "second_fan", device_id=home.device)
    await home.setup()
    fan = home.stays["fan"]
    registry = er.async_get(hass)
    assert home.members(home.living, "fan", "fan_groups") == {fan, second}
    expected = {second}
    if change == "remove":
        registry.async_remove(fan)
    elif change == "disable":
        registry.async_update_entity(fan, disabled_by=er.RegistryEntryDisabler.USER)
    elif change == "rename":
        registry.async_update_entity(fan, new_entity_id="fan.renamed")
        hass.states.async_set("fan.renamed", STATE_OFF)
        expected = {second, "fan.renamed"}
    else:
        registry.async_update_entity(fan, device_id=None)
    await home.settle()
    assert home.members(home.living, "fan", "fan_groups") == expected
    assert fan not in home.loaded(home.living, "fan")

    if change == "disable":
        registry.async_update_entity(fan, disabled_by=None)
        hass.states.async_set(fan, STATE_OFF)
        await home.settle()
        assert home.members(home.living, "fan", "fan_groups") == {fan, second}


async def test_removing_the_device_removes_its_entities(hass, home) -> None:
    """Removing the device removes its entities from the groups."""
    spare = _entity(hass, "fan", "spare_fan", area_id=home.living)
    await home.setup()
    dr.async_get(hass).async_remove_device(home.device)
    await home.settle()
    assert home.members(home.living, "fan", "fan_groups") == {spare}
    assert home.stays["fan"] not in home.loaded(home.living, "fan")


async def test_without_auto_reload_aggregates_drop_the_moved_sensor(hass, home) -> None:
    """The aggregates refresh on registry events even when reloading is switched off."""
    second = _entity(
        hass,
        "sensor",
        "second_temperature",
        device_id=home.device,
        state="22",
        device_class="temperature",
        unit_of_measurement="°C",
    )
    off = {"reload_on_registry_change": False}
    await home.setup(living=dict(off), hall=dict(off))
    sensor = home.stays["sensor"]
    assert home.members(home.living, "sensor", "aggregate_temperature") == {
        sensor,
        second,
    }
    er.async_get(hass).async_update_entity(sensor, area_id=home.hall)
    await home.settle()
    assert home.members(home.living, "sensor", "aggregate_temperature") == {second}
    assert sensor in home.members(home.hall, "sensor", "aggregate_temperature")


async def test_reload_and_unload_keep_the_assignment(hass, home) -> None:
    """A technical reload and a cold start give the same result, without duplicates."""
    await home.setup()

    def snapshot():
        return {
            (area_id, domain): home.loaded(area_id, domain)
            for area_id in (home.living, home.hall)
            for domain in _DOMAINS
        }

    before = snapshot()
    registered = set(er.async_get(hass).entities)
    assert await hass.config_entries.async_reload(home.entry.entry_id)
    await home.settle()
    assert snapshot() == before
    assert await hass.config_entries.async_unload(home.entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(home.entry.entry_id)
    await home.settle()
    assert snapshot() == before
    assert set(er.async_get(hass).entities) == registered


async def test_manual_light_and_switch_groups_keep_foreign_members(hass, home) -> None:
    """Manual groups switch lamps and switches of other Areas, with real calls."""
    lamp = home.moved["light"]
    switch = home.moved["switch"]
    await home.setup(
        living={
            "features": {
                "light_groups": {"overhead_lights": [lamp]},
            }
        }
    )
    living = home.area(home.living)
    assert lamp not in home.loaded(home.living, "light")
    (group,) = home.generated(home.living, "light", "overhead_lights")
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": group}, blocking=True
    )
    await hass.async_block_till_done()
    assert ("light", "turn_on", [lamp]) in home.calls

    # Saving switch groups is covered in test_switch_group_configuration.py; here the
    # selection is placed on the runtime Area to build the groups from it directly.
    living.config["features"]["switch_groups"] = {"task_switches": [switch]}
    groups = _build_switch_groups(living)
    assert {member for item in groups for member in item._group_entities} == {switch}


async def test_unusable_selections_are_not_used(hass, home) -> None:
    """Excluded, disabled and unknown selections stay unused."""
    registry = er.async_get(hass)
    usable = home.moved["media_player"]
    excluded = home.stays["media_player"]
    disabled = _entity(hass, "media_player", "disabled_player", area_id=home.hall)
    registry.async_update_entity(disabled, disabled_by=er.RegistryEntryDisabler.USER)
    hass.states.async_set("media_player.template", STATE_OFF)
    config = {"exclude_entities": [excluded]}
    assert configured_entity_usable(hass, config, usable)
    assert configured_entity_usable(hass, config, "media_player.template")
    for entity_id in (excluded, disabled, "media_player.unknown"):
        assert not configured_entity_usable(hass, config, entity_id), entity_id


async def test_migration_candidates_use_the_effective_area(hass, home) -> None:
    """The legacy primary source migration never picks an overridden sensor."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    for area_id, expected in (
        (home.living, home.stays["sensor"]),
        (home.hall, home.moved["sensor"]),
    ):
        found = _eligible_primary_sources(hass, entry, {"id": area_id})
        assert found[SensorDeviceClass.TEMPERATURE] == [expected]
