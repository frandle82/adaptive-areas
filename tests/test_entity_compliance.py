"""Quality Scale rules entity-unique-id and has-entity-name for every entity class.

Static checks run over every concrete ``AdaptiveEntity`` subclass found by importing the
whole integration package. Live checks run a setup with several Areas and all Meta Areas
and compare the entity registry before and after a reload and an Area rename.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, entity_registry as er

import custom_components.adaptive_areas as integration
from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
    CONF_FEATURE_PRESENCE_HOLD,
    CONF_FEATURE_ROOM_USAGE,
    CONF_FEATURE_WASP_IN_A_BOX,
    DOMAIN,
)
from tests.const import MOCK_AREAS, MockAreaIds
from tests.helpers import (
    global_config_entry,
    async_settle_meta_area_reloads,
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)


def _all_entity_classes() -> list[type[AdaptiveEntity]]:
    """Import every module of the integration and collect the entity classes."""
    for module in pkgutil.walk_packages(
        integration.__path__, f"{integration.__name__}."
    ):
        importlib.import_module(module.name)
    found: dict[str, type[AdaptiveEntity]] = {}
    pending = list(AdaptiveEntity.__subclasses__())
    while pending:
        cls = pending.pop()
        found[f"{cls.__module__}.{cls.__qualname__}"] = cls
        pending.extend(cls.__subclasses__())
    return [
        found[key]
        for key in sorted(found)
        if key.startswith(f"{integration.__name__}.")
    ]


ENTITY_CLASSES = _all_entity_classes()


def test_entity_classes_were_discovered() -> None:
    """The discovery finds the platforms' entity classes (guards the parametrisation)."""
    names = {cls.__name__ for cls in ENTITY_CLASSES}
    assert len(ENTITY_CLASSES) >= 25
    assert {
        "AdaptiveLightGroup",
        "SwitchBase",
        "AreaEnergyAggregateSensor",
        "AreaAwareMediaPlayer",
        "AreaCoverGroup",
        "AreaFanGroup",
        "AreaStateBinarySensor",
    } <= names


@pytest.mark.parametrize("cls", ENTITY_CLASSES, ids=lambda cls: cls.__qualname__)
def test_entity_class_uses_entity_names(cls: type[AdaptiveEntity]) -> None:
    """Every entity class inherits has_entity_name=True and never switches it off."""
    # Home Assistant turns ``_attr_*`` class attributes into cached properties, so the
    # value is read from an instance (no constructor needed for a class default).
    assert cls.__new__(cls).has_entity_name is True
    for klass in inspect.getmro(cls):
        if klass is AdaptiveEntity:
            break
        assert "has_entity_name" not in klass.__dict__


@pytest.mark.parametrize("cls", ENTITY_CLASSES, ids=lambda cls: cls.__qualname__)
def test_entity_constructor_reaches_the_identity_assignment(
    cls: type[AdaptiveEntity],
) -> None:
    """A class that defines __init__ passes through AdaptiveEntity.

    ``AdaptiveEntity`` is the only place that assigns ``_attr_unique_id``.
    """
    if "__init__" not in cls.__dict__:
        return
    source = inspect.getsource(cls.__dict__["__init__"])
    adaptive_bases = {
        base.__name__
        for base in cls.__mro__
        if base is not cls and issubclass(base, AdaptiveEntity)
    }
    assert "super().__init__" in source or any(
        f"{name}.__init__" in source for name in adaptive_bases
    ), f"{cls.__qualname__}.__init__ bypasses AdaptiveEntity"


def test_unique_id_is_assigned_in_one_place() -> None:
    """No entity module assigns its own unique ID."""
    root = Path(integration.__file__).parent
    offenders = [
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "_attr_unique_id =" in path.read_text()
        or "self._attr_unique_id=" in path.read_text()
    ]
    assert offenders == ["base/entities.py"]


def _entry(area: MockAreaIds) -> MockConfigEntry:
    data = get_basic_config_entry_data(area)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {},
        CONF_FEATURE_PRESENCE_HOLD: {},
        CONF_FEATURE_ROOM_USAGE: {},
        CONF_FEATURE_WASP_IN_A_BOX: {},
        CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER: {},
    }
    return global_config_entry(data)


def _identities(hass: HomeAssistant) -> dict[str, tuple[str, str | None]]:
    """Map unique id to (entity id, device id) for every entity of the integration."""
    registry = er.async_get(hass)
    return {
        e.unique_id: (e.entity_id, e.device_id)
        for e in registry.entities.values()
        if e.platform == DOMAIN
    }


async def _setup(hass: HomeAssistant) -> list[MockConfigEntry]:
    areas = [area for area in MockAreaIds if MOCK_AREAS[area]["type"] != "meta"]
    entries = [_entry(area) for area in areas]
    await init_integration(hass, entries, areas=areas)
    return entries


async def test_unique_ids_are_unique_stable_and_named(hass: HomeAssistant) -> None:
    """All entities of all Areas, floors and Meta Areas have distinct, stable IDs."""
    entries = await _setup(hass)
    registry = er.async_get(hass)
    owned = [e for e in registry.entities.values() if e.platform == DOMAIN]
    assert len(owned) > 20
    assert {e.domain for e in owned} >= {"binary_sensor", "switch"}
    unique_ids = [e.unique_id for e in owned]
    assert all(unique_ids)
    assert len(unique_ids) == len(set(unique_ids)), "duplicate unique IDs"
    assert len({e.entity_id for e in owned}) == len(owned)
    assert all(e.has_entity_name for e in owned), [
        e.entity_id for e in owned if not e.has_entity_name
    ]
    assert all(e.device_id for e in owned), "entity without Area device"
    before = _identities(hass)

    for entry in entries:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    await async_settle_meta_area_reloads(hass)

    assert _identities(hass) == before
    await shutdown_integration(hass, entries)


async def test_area_rename_keeps_unique_and_entity_ids(hass: HomeAssistant) -> None:
    """Renaming a Home Assistant Area changes neither unique IDs nor entity IDs."""
    entries = await _setup(hass)
    before = _identities(hass)
    area_registry = ar.async_get(hass)
    area = area_registry.async_get_area_by_name(MockAreaIds.KITCHEN.value)
    assert area is not None

    area_registry.async_update(area.id, name="Renamed Kitchen")
    await hass.async_block_till_done()
    await async_settle_meta_area_reloads(hass)

    assert _identities(hass) == before
    await shutdown_integration(hass, entries)


async def test_every_platform_creates_stable_named_entities(
    hass: HomeAssistant,
) -> None:
    """Cover, media player, sensor and switch entities follow the rules too."""
    from homeassistant.components.sensor.const import SensorDeviceClass
    from homeassistant.const import UnitOfEnergy

    from custom_components.adaptive_areas.const import (
        CONF_AGGREGATES_MIN_ENTITIES,
        CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
        CONF_FEATURE_COVER_GROUPS,
        CONF_FEATURE_LIGHT_GROUPS,
        CONF_FEATURE_MEDIA_PLAYER_GROUPS,
    )
    from tests.helpers import setup_mock_entities
    from tests.mocks import MockCover, MockLight, MockMediaPlayer, MockSensor

    area = MockAreaIds.KITCHEN
    await setup_mock_entities(
        hass,
        "cover",
        {area: [MockCover(name="blind", unique_id="blind", device_class="blind")]},
    )
    await setup_mock_entities(
        hass,
        "media_player",
        {area: [MockMediaPlayer(name="tv", unique_id="tv")]},
    )
    await setup_mock_entities(
        hass,
        "light",
        {area: [MockLight(name="lamp", state="off", unique_id="lamp")]},
    )
    await setup_mock_entities(
        hass,
        "sensor",
        {
            area: [
                MockSensor(
                    name="meter",
                    unique_id="meter",
                    native_value=1,
                    device_class=SensorDeviceClass.ENERGY,
                    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    extra_state_attributes={
                        "unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR
                    },
                )
            ]
        },
    )
    data = get_basic_config_entry_data(area)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_COVER_GROUPS: {},
        CONF_FEATURE_MEDIA_PLAYER_GROUPS: {},
        CONF_FEATURE_LIGHT_GROUPS: {},
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["energy"],
        },
        CONF_FEATURE_PRESENCE_HOLD: {},
    }
    entry = global_config_entry(data)
    await init_integration(hass, [entry], areas=[area])

    owned = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {e.domain for e in owned} >= {
        "binary_sensor",
        "cover",
        "media_player",
        "sensor",
        "switch",
    }
    assert all(e.unique_id and e.has_entity_name for e in owned)
    assert len({e.unique_id for e in owned}) == len(owned)
    before = _identities(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _identities(hass) == before
    await shutdown_integration(hass, [entry])
