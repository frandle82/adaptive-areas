"""Migration safety checks refuse every unsafe state before anything is changed."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas import migration
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_ID,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    LEGACY_ENTRY_MAJOR_VERSION,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.migration import (
    MigrationCleanupError,
    MigrationPhase,
    MigrationPrecheckError,
    MigrationRemoveError,
    MigrationState,
    MigrationTransferError,
    MigrationVerifyResult,
)


def _legacy(area_id, version=LEGACY_ENTRY_MAJOR_VERSION) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, data={CONF_ID: area_id}, version=version, title=str(area_id)
    )


def _container() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=GLOBAL_ENTRY_UNIQUE_ID,
        data={CONF_GLOBAL_ENTRY: True},
        options={CONF_AREAS: {"kitchen": {}}},
        version=AdaptiveConfigEntryVersion.MAJOR,
    )


@pytest.mark.parametrize(
    "entries,message",
    [
        ([_container(), _container()], "multiple global entries"),
        ([_container()], "no legacy entries"),
        (
            [_legacy("kitchen", LEGACY_ENTRY_MAJOR_VERSION + 1)],
            "unsupported legacy version",
        ),
        ([_legacy(None)], "missing area id"),
        ([_legacy("")], "missing area id"),
        ([_legacy("kitchen"), _legacy("kitchen")], "duplicate area id"),
    ],
)
def test_precheck_rejects_unsafe_inputs(entries, message) -> None:
    """Each unsafe legacy set is refused with its own reason."""
    with pytest.raises(MigrationPrecheckError, match=message):
        migration.precheck(entries)


async def test_global_entry_factory_refuses_ambiguous_containers(
    hass: HomeAssistant,
) -> None:
    """Two containers can never be resolved to one target."""
    _container().add_to_hass(hass)
    _container().add_to_hass(hass)
    with pytest.raises(migration.GlobalEntryFactoryError, match="multiple"):
        await migration.async_get_or_create_global_entry(hass)


async def test_global_entry_factory_rejects_invalid_existing_container(
    hass: HomeAssistant,
) -> None:
    """A container with the wrong version is not reused."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=GLOBAL_ENTRY_UNIQUE_ID,
        data={CONF_GLOBAL_ENTRY: True},
        version=AdaptiveConfigEntryVersion.MAJOR + 1,
    )
    entry.add_to_hass(hass)
    with pytest.raises(migration.GlobalEntryFactoryError, match="invalid"):
        await migration.async_get_or_create_global_entry(hass)


async def test_unloading_legacy_entries_reports_failures(
    hass: HomeAssistant,
) -> None:
    """A legacy entry that refuses to unload stops the migration."""
    entry = _legacy("kitchen")
    entry.add_to_hass(hass)
    unload = next(
        getattr(migration, name)
        for name in dir(migration)
        if name.startswith("async_unload") and "legacy" in name
    )
    with (
        patch.object(
            hass.config_entries, "async_unload", AsyncMock(return_value=False)
        ),
        pytest.raises(MigrationTransferError, match="failed to unload"),
    ):
        await unload(hass, [entry])


def _state(**kwargs) -> MigrationState:
    base = {
        "migration_version": 1,
        "migration_phase": MigrationPhase.VERIFY,
        "source_entry_ids": ["a", "b"],
        "target_entry_id": "target",
        "area_ids": ["kitchen"],
    }
    base.update(kwargs)
    return MigrationState(**base)


OK = MigrationVerifyResult(success=True, errors=[], warnings=[])


@pytest.mark.parametrize(
    "state,verify,message",
    [
        (_state(), MigrationVerifyResult(False, ["x"], []), "did not succeed"),
        (_state(target_entry_id=None), OK, "missing target entry id"),
        (_state(source_entry_ids=["a", "a"]), OK, "duplicate source entry id"),
        (_state(source_entry_ids=["a", "target"]), OK, "listed as a source"),
        (_state(), OK, "missing or invalid global target entry"),
    ],
)
def test_removal_preconditions_reject_unsafe_state(
    hass: HomeAssistant, state, verify, message
) -> None:
    """Nothing is removed unless the verified transfer is intact."""
    with pytest.raises(MigrationRemoveError, match=message):
        migration._validate_removal_preconditions(hass, state, verify)


async def test_removal_preconditions_check_each_source(hass: HomeAssistant) -> None:
    """Missing, foreign, container and still-loaded sources are all refused."""
    target = _container()
    target.add_to_hass(hass)
    good = _legacy("kitchen")
    good.add_to_hass(hass)

    def state(*ids):
        return _state(target_entry_id=target.entry_id, source_entry_ids=list(ids))

    with pytest.raises(MigrationRemoveError, match="unexpectedly missing"):
        migration._validate_removal_preconditions(hass, state("nope"), OK)

    foreign = MockConfigEntry(domain="other")
    foreign.add_to_hass(hass)
    with pytest.raises(MigrationRemoveError, match="invalid legacy source"):
        migration._validate_removal_preconditions(hass, state(foreign.entry_id), OK)
    second_container = _container()
    second_container.add_to_hass(hass)
    with pytest.raises(MigrationRemoveError, match="invalid legacy source"):
        migration._validate_removal_preconditions(
            hass, state(second_container.entry_id), OK
        )

    good.mock_state(hass, ConfigEntryState.LOADED)
    with pytest.raises(MigrationRemoveError, match="not unloaded"):
        migration._validate_removal_preconditions(hass, state(good.entry_id), OK)

    good.mock_state(hass, ConfigEntryState.NOT_LOADED)
    resolved_target, sources = migration._validate_removal_preconditions(
        hass, state(good.entry_id), OK
    )
    assert resolved_target is target
    assert sources == [good]


async def test_cleanup_requires_every_invariant(hass: HomeAssistant) -> None:
    """Recovery data is only discarded when the container is complete and alone."""
    target = _container()
    target.add_to_hass(hass)

    def run(**kwargs):
        state = _state(
            migration_phase=MigrationPhase.VERIFY,
            target_entry_id=kwargs.pop("target_entry_id", target.entry_id),
            removed_source_entry_ids=kwargs.pop("removed", ["a", "b"]),
            **kwargs,
        )
        return migration.async_cleanup_migration(hass, state)

    with pytest.raises(MigrationCleanupError, match="legacy source entries remain"):
        await run(removed=["a"])
    with pytest.raises(MigrationCleanupError, match="missing target entry id"):
        await run(target_entry_id=None)
    with pytest.raises(MigrationCleanupError, match="missing or invalid global target"):
        await run(target_entry_id="unknown")

    hass.config_entries.async_update_entry(
        target, version=AdaptiveConfigEntryVersion.MAJOR + 1
    )
    with pytest.raises(MigrationCleanupError, match="invalid global target version"):
        await run()
    hass.config_entries.async_update_entry(
        target, version=AdaptiveConfigEntryVersion.MAJOR
    )

    other = _container()
    other.add_to_hass(hass)
    with pytest.raises(MigrationCleanupError, match="global entry invariant"):
        await run()
    await hass.config_entries.async_remove(other.entry_id)

    legacy = _legacy("kitchen")
    legacy.add_to_hass(hass)
    with pytest.raises(MigrationCleanupError, match="still exists"):
        await run(source_entry_ids=[legacy.entry_id], removed=[legacy.entry_id])
    await hass.config_entries.async_remove(legacy.entry_id)

    with pytest.raises(MigrationCleanupError, match="areas invariant"):
        await run(area_ids=["kitchen", "not_configured"])

    complete = migration.MigrationState(
        1, MigrationPhase.COMPLETE, ["a"], target.entry_id, ["kitchen"], ["a"]
    )
    assert await migration.async_cleanup_migration(hass, complete) is complete
