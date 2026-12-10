"""The setting that provides the entities of the Global Meta Area (Phase 20).

The Global Meta Area itself, its configuration and every other Area stay as they are;
only the Home Assistant entities of its device are provided or suspended.
"""

from __future__ import annotations

import copy
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_registry import RegistryEntryDisabler
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_GLOBAL_ENTITIES,
    CONF_GLOBAL_ENTITIES_ENABLED,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.entity_identity import (
    area_device_identifier,
)
from custom_components.adaptive_areas.helpers.global_entities import (
    GLOBAL_ENTITY_DEPENDENCIES,
    GLOBAL_ENTITY_KINDS,
    KIND_AGGREGATES,
    KIND_LIGHT_GROUPS,
    KIND_PRESENCE,
    GlobalEntitySettings,
    kind_of_unique_id,
    read_global_entity_settings,
    validate_global_entity_options,
)
from tests.test_area_crud import _call
from tests.test_dashboard_presence_state import multi_area  # noqa: F401

GLOBAL_PRESENCE = "binary_sensor.adaptive_areas_presence_tracking_global_area_state"
GLOBAL_MOTION = "binary_sensor.adaptive_areas_aggregates_global_aggregate_motion"
KITCHEN_PRESENCE = "binary_sensor.adaptive_areas_presence_tracking_kitchen_area_state"

GET = "adaptive_areas/get_global_configuration"
UPDATE = "adaptive_areas/update_global_configuration"


def _entry(hass: HomeAssistant) -> Any:
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    return entry


def _device_entities(hass: HomeAssistant, slug: str) -> dict[str, er.RegistryEntry]:
    """Return the registered entities of one Area device by entity ID."""
    entry = _entry(hass)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    device = next(d for d in devices if area_device_identifier(slug) in d.identifiers)
    return {
        e.entity_id: e
        for e in er.async_entries_for_device(
            er.async_get(hass), device.id, include_disabled_entities=True
        )
    }


def _identity(hass: HomeAssistant) -> dict[str, str]:
    """Entity ID to unique ID of everything this integration registered."""
    registry = er.async_get(hass)
    return {
        e.entity_id: e.unique_id
        for e in er.async_entries_for_config_entry(registry, _entry(hass).entry_id)
    }


async def _update(hass: HomeAssistant, **options: Any) -> dict[str, Any]:
    return await _call(hass, UPDATE, options=options)


@pytest.mark.usefixtures("multi_area")
async def test_existing_entry_keeps_providing_every_global_entity(
    hass: HomeAssistant,
) -> None:
    """1. Without the setting the former behaviour is unchanged and nothing is stored."""
    entry = _entry(hass)
    assert CONF_GLOBAL_ENTITIES_ENABLED not in entry.options.get(
        CONF_GLOBAL_OPTIONS, {}
    )
    view = await _call(hass, GET)
    assert view["options"][CONF_GLOBAL_ENTITIES_ENABLED] is True
    assert view["options"][CONF_GLOBAL_ENTITIES] == list(GLOBAL_ENTITY_KINDS)
    entities = _device_entities(hass, "global")
    assert GLOBAL_PRESENCE in entities and GLOBAL_MOTION in entities
    assert all(e.disabled_by is None for e in entities.values())
    assert hass.states.get(GLOBAL_PRESENCE) is not None
    # Reading changed nothing and the registry was not touched.
    assert CONF_GLOBAL_ENTITIES_ENABLED not in entry.options.get(
        CONF_GLOBAL_OPTIONS, {}
    )


@pytest.mark.usefixtures("multi_area")
async def test_master_switch_off_suspends_only_the_global_entities(
    hass: HomeAssistant,
) -> None:
    """2./10./11. Off: global entities are disabled by the integration, nothing else."""
    entry = _entry(hass)
    identity_before = _identity(hass)
    areas_before = copy.deepcopy(entry.options[CONF_AREAS])
    kitchen_before = hass.states.get(KITCHEN_PRESENCE).state
    others_before = {
        k: v
        for k, v in _device_entities(hass, "kitchen").items()
        if v.disabled_by is None
    }
    light_calls = async_mock_service(hass, "light", "turn_off")
    light_calls += async_mock_service(hass, "light", "turn_on")
    switch_calls = async_mock_service(hass, "switch", "turn_off")

    result = await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    assert result["ok"] and result["options"][CONF_GLOBAL_ENTITIES_ENABLED] is False

    entities = _device_entities(hass, "global")
    assert entities, "registry entries stay"
    assert all(
        e.disabled_by is RegistryEntryDisabler.INTEGRATION for e in entities.values()
    )
    assert hass.states.get(GLOBAL_PRESENCE) is None
    assert hass.states.get(GLOBAL_MOTION) is None
    # No entity was removed or renamed; other Areas are untouched.
    assert _identity(hass) == identity_before
    assert hass.states.get(KITCHEN_PRESENCE).state == kitchen_before
    assert {
        k for k, v in _device_entities(hass, "kitchen").items() if v.disabled_by is None
    } == set(others_before)
    # The Areas, including the Global Meta Area, are still configured and loaded.
    assert entry.options[CONF_AREAS] == areas_before
    assert any(a.is_meta() and a.id == "global" for a in iter_runtime_areas(hass))
    # Nothing was switched.
    assert not light_calls and not switch_calls


@pytest.mark.usefixtures("multi_area")
async def test_reactivation_restores_the_same_entities_without_duplicates(
    hass: HomeAssistant,
) -> None:
    """3./8./9. Back on: same entity and unique IDs, enabled, no duplicates."""
    identity_before = _identity(hass)
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: True})

    assert _identity(hass) == identity_before
    entities = _device_entities(hass, "global")
    assert all(e.disabled_by is None for e in entities.values())
    assert hass.states.get(GLOBAL_PRESENCE) is not None
    assert hass.states.get(GLOBAL_MOTION) is not None
    unique_ids = [e.unique_id for e in er.async_get(hass).entities.values()]
    assert len(unique_ids) == len(set(unique_ids))


@pytest.mark.usefixtures("multi_area")
async def test_selection_is_stored_and_survives_a_reload(hass: HomeAssistant) -> None:
    """4./5./6./7. A selection provides only the chosen groups and survives a reload."""
    result = await _update(hass, **{CONF_GLOBAL_ENTITIES: [KIND_PRESENCE]})
    assert result["ok"]
    assert result["options"][CONF_GLOBAL_ENTITIES] == [KIND_PRESENCE]

    def _check() -> None:
        entities = _device_entities(hass, "global")
        assert entities[GLOBAL_PRESENCE].disabled_by is None
        assert entities[GLOBAL_MOTION].disabled_by is RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(GLOBAL_PRESENCE) is not None
        assert hass.states.get(GLOBAL_MOTION) is None

    _check()
    assert _entry(hass).options[CONF_GLOBAL_OPTIONS][CONF_GLOBAL_ENTITIES] == [
        KIND_PRESENCE
    ]
    await hass.config_entries.async_reload(_entry(hass).entry_id)
    await hass.async_block_till_done()
    _check()
    view = await _call(hass, GET)
    assert view["options"][CONF_GLOBAL_ENTITIES] == [KIND_PRESENCE]
    kinds = {item["kind"]: item for item in view["global_entities"]}
    assert kinds[KIND_PRESENCE]["selected"] is True
    assert kinds[KIND_AGGREGATES]["selected"] is False
    assert kinds[KIND_AGGREGATES]["registered"] > 0
    assert kinds[KIND_AGGREGATES]["available"] == 0  # selected is not available


@pytest.mark.usefixtures("multi_area")
async def test_repeated_reloads_with_the_setting_off_are_stable(
    hass: HomeAssistant,
) -> None:
    """Reload keeps the registry stable: no duplicates, no removal, still suspended."""
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    identity = _identity(hass)
    for _ in range(2):
        await hass.config_entries.async_reload(_entry(hass).entry_id)
        await hass.async_block_till_done()
    assert _identity(hass) == identity
    assert all(
        e.disabled_by is RegistryEntryDisabler.INTEGRATION
        for e in _device_entities(hass, "global").values()
    )


@pytest.mark.usefixtures("multi_area")
async def test_an_entity_the_user_disabled_is_never_enabled_again(
    hass: HomeAssistant,
) -> None:
    """Only entries this setting disabled come back; the user's choice is kept."""
    registry = er.async_get(hass)
    registry.async_update_entity(GLOBAL_MOTION, disabled_by=RegistryEntryDisabler.USER)
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    assert registry.async_get(GLOBAL_MOTION).disabled_by is RegistryEntryDisabler.USER
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: True})
    assert registry.async_get(GLOBAL_MOTION).disabled_by is RegistryEntryDisabler.USER
    assert registry.async_get(GLOBAL_PRESENCE).disabled_by is None


@pytest.mark.usefixtures("multi_area")
@pytest.mark.parametrize(
    "disabler",
    # CONFIG_ENTRY is owned by Home Assistant, which clears it when the entry loads;
    # the reconciliation never writes it either way (it only touches INTEGRATION/None).
    [RegistryEntryDisabler.USER, RegistryEntryDisabler.DEVICE],
)
async def test_other_disablers_are_never_changed_by_the_setting(
    hass: HomeAssistant, disabler: RegistryEntryDisabler
) -> None:
    """Whoever else disabled an entry keeps it: off, on and across reloads."""
    registry = er.async_get(hass)
    registry.async_update_entity(GLOBAL_MOTION, disabled_by=disabler)
    for enabled in (False, True, False, True):
        await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: enabled})
        assert registry.async_get(GLOBAL_MOTION).disabled_by is disabler
    await hass.config_entries.async_reload(_entry(hass).entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(GLOBAL_MOTION).disabled_by is disabler
    assert hass.states.get(GLOBAL_MOTION) is None


@pytest.mark.usefixtures("multi_area")
async def test_entries_of_other_areas_are_never_touched(hass: HomeAssistant) -> None:
    """A normal Area's entry disabled by the integration stays so; only global ones move."""
    registry = er.async_get(hass)
    registry.async_update_entity(
        KITCHEN_PRESENCE, disabled_by=RegistryEntryDisabler.INTEGRATION
    )
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: True})
    assert (
        registry.async_get(KITCHEN_PRESENCE).disabled_by
        is RegistryEntryDisabler.INTEGRATION
    )
    assert registry.async_get(GLOBAL_PRESENCE).disabled_by is None


@pytest.mark.usefixtures("multi_area")
async def test_only_suspended_kinds_are_enabled_again(hass: HomeAssistant) -> None:
    """Selecting a kind again enables just that kind's suspended entries."""
    registry = er.async_get(hass)
    await _update(hass, **{CONF_GLOBAL_ENTITIES: [KIND_PRESENCE]})
    assert (
        registry.async_get(GLOBAL_MOTION).disabled_by
        is RegistryEntryDisabler.INTEGRATION
    )
    assert registry.async_get(GLOBAL_PRESENCE).disabled_by is None
    identity = _identity(hass)
    await _update(hass, **{CONF_GLOBAL_ENTITIES: [KIND_PRESENCE, KIND_AGGREGATES]})
    assert registry.async_get(GLOBAL_MOTION).disabled_by is None
    assert _identity(hass) == identity


@pytest.mark.usefixtures("multi_area")
async def test_registry_state_after_restart_is_reconciled_without_new_writes(
    hass: HomeAssistant,
) -> None:
    """Origin comes from the registry itself: a reload (restart) changes nothing more."""
    registry = er.async_get(hass)
    await _update(hass, **{CONF_GLOBAL_ENTITIES_ENABLED: False})
    snapshot = {
        e.entity_id: (e.disabled_by, e.unique_id, e.modified_at)
        for e in er.async_entries_for_config_entry(registry, _entry(hass).entry_id)
    }
    await hass.config_entries.async_reload(_entry(hass).entry_id)
    await hass.async_block_till_done()
    assert snapshot == {
        e.entity_id: (e.disabled_by, e.unique_id, e.modified_at)
        for e in er.async_entries_for_config_entry(registry, _entry(hass).entry_id)
    }


def test_the_integration_never_disables_an_entity_by_default() -> None:
    """Invariant the re-enabling relies on.

    Home Assistant sets `disabled_by=INTEGRATION` itself only for entities that are
    disabled by default. As long as no entity of this integration is, an entry disabled
    by the integration was suspended by the global setting, so its origin needs no extra
    persistence. A new default-disabled entity must add a marker before it is allowed.
    """
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "custom_components/adaptive_areas"
    offenders = [
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "entity_registry_enabled_default" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.usefixtures("multi_area")
async def test_invalid_values_are_refused_without_a_change_or_reload(
    hass: HomeAssistant,
) -> None:
    """15./16. Invalid values and unknown groups never reach the storage."""
    entry = _entry(hass)
    before = copy.deepcopy(dict(entry.options))
    for options in (
        {CONF_GLOBAL_ENTITIES_ENABLED: "yes"},
        {CONF_GLOBAL_ENTITIES: "presence_tracking"},
        {CONF_GLOBAL_ENTITIES: [KIND_PRESENCE, "nonsense"]},
        {CONF_GLOBAL_ENTITIES: [KIND_LIGHT_GROUPS]},  # needs the presence entity
        {CONF_GLOBAL_ENTITIES: [1]},
    ):
        result = await _call(hass, UPDATE, options=options)
        assert result["ok"] is False and result["errors"], options
    assert dict(entry.options) == before


@pytest.mark.usefixtures("multi_area")
async def test_unchanged_effective_value_writes_nothing(hass: HomeAssistant) -> None:
    """Sending the value the panel just read (the effective default) is no change."""
    entry = _entry(hass)
    before = copy.deepcopy(dict(entry.options))
    result = await _update(
        hass,
        **{
            CONF_GLOBAL_ENTITIES_ENABLED: True,
            CONF_GLOBAL_ENTITIES: list(GLOBAL_ENTITY_KINDS),
        },
    )
    assert result["ok"]
    assert dict(entry.options) == before


def test_settings_are_read_tolerantly() -> None:
    """Missing or invalid stored values mean the former default, never a failure."""
    everything = frozenset(GLOBAL_ENTITY_KINDS)
    assert read_global_entity_settings(None).kinds() == everything
    assert read_global_entity_settings({}).kinds() == everything
    assert (
        read_global_entity_settings({CONF_GLOBAL_ENTITIES_ENABLED: "no"}).kinds()
        == everything
    )
    assert (
        read_global_entity_settings({CONF_GLOBAL_ENTITIES: "x"}).kinds() == everything
    )
    assert (
        read_global_entity_settings({CONF_GLOBAL_ENTITIES_ENABLED: False}).kinds()
        == frozenset()
    )
    # Unknown stored groups are ignored but never rewritten.
    stored = {CONF_GLOBAL_ENTITIES: [KIND_PRESENCE, "future_kind"]}
    assert read_global_entity_settings(stored).kinds() == {KIND_PRESENCE}
    assert stored[CONF_GLOBAL_ENTITIES] == [KIND_PRESENCE, "future_kind"]


def test_a_group_without_its_dependency_is_not_provided() -> None:
    """A stored but invalid combination is never provided."""
    for kind, needs in GLOBAL_ENTITY_DEPENDENCIES.items():
        settings = GlobalEntitySettings(True, (kind,))
        assert settings.kinds() == frozenset()
        assert validate_global_entity_options({CONF_GLOBAL_ENTITIES: [kind]})
        both = GlobalEntitySettings(True, (kind, *needs))
        assert kind in both.kinds()
        assert not validate_global_entity_options(
            {CONF_GLOBAL_ENTITIES: [kind, *needs]}
        )


def test_unique_ids_map_to_the_creating_feature() -> None:
    """The group of a registered entity is read from its generated unique ID."""
    uid = "adaptive_areas_{}_global"
    cases = {
        ("presence_tracking", "binary_sensor"): KIND_PRESENCE,
        ("aggregates", "sensor"): KIND_AGGREGATES,
        ("aggregates", "binary_sensor"): KIND_AGGREGATES,
        ("threshold", "binary_sensor"): KIND_AGGREGATES,
        ("light_groups", "light"): KIND_LIGHT_GROUPS,
    }
    for (feature, domain), kind in cases.items():
        unique_id = f"adaptive_areas_{feature}_{domain}_global_x"
        assert kind_of_unique_id(unique_id, domain, "global") == kind, uid
    # Another Area, a foreign unique ID and a feature the Global Area never has.
    assert (
        kind_of_unique_id(
            "adaptive_areas_aggregates_sensor_kitchen_x", "sensor", "global"
        )
        is None
    )
    assert kind_of_unique_id("other_unique_id", "sensor", "global") is None
    assert (
        kind_of_unique_id(
            "adaptive_areas_presence_hold_switch_global", "switch", "global"
        )
        is None
    )


@pytest.mark.parametrize("language", ["en", "de"])
def test_panel_texts_exist_for_every_group(language: str) -> None:
    """19./20. Every group, its description and the card texts exist in both languages."""
    from custom_components.adaptive_areas.dashboard_texts import load_dashboard_texts

    texts = load_dashboard_texts(language)
    english = load_dashboard_texts("en")
    keys = [f"geKind_{k}" for k in GLOBAL_ENTITY_KINDS]
    keys += [f"geDesc_{k}" for k in GLOBAL_ENTITY_KINDS]
    keys += [
        "globalEntities",
        "globalEntitiesIntro",
        "globalEntitiesEnabled",
        "globalEntitiesDisableHint",
        "geOff",
        "geAvailable",
        "geNoEntities",
        "geProvided",
        "geNotProvided",
        "geNeeds",
        "saveErrGlobalEntities",
    ]
    prefix = "component.adaptive_areas.dashboard."
    for key in keys:
        full = prefix + key
        assert isinstance(texts.get(full), str) and texts[full].strip(), key
        if language == "de":
            assert texts[full] != english[full], f"{key} is not translated"
