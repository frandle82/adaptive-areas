"""The test setup helper waits for debounced Meta Area reloads, with a bounded loop.

`async_settle_meta_area_reloads` advances the clock only while a Meta Area has a
reload pending, for at most `_META_RELOAD_ROUNDS` rounds. Reloads that settle in
the last allowed round are complete; only reloads still pending after it fail.
"""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant

from tests import helpers


class _FakeMeta:
    """A Meta Area whose reload is pending for a fixed number of clock advances."""

    def __init__(self, rounds: int | None) -> None:
        self._rounds = rounds
        self.advances = 0

    def is_meta(self) -> bool:
        return True

    @property
    def reloading(self) -> bool:
        return self._rounds is None or self.advances < self._rounds


@pytest.fixture(name="settle")
def settle_fixture(monkeypatch):
    """Run the helper with fake Meta Areas; return the number of clock advances."""

    def install(*metas: _FakeMeta) -> None:
        monkeypatch.setattr(
            "custom_components.adaptive_areas.helpers.area.iter_runtime_areas",
            lambda _hass: list(metas),
        )

        def advance(_hass, _time) -> None:
            for meta in metas:
                meta.advances += 1

        monkeypatch.setattr(helpers, "async_fire_time_changed", advance)

    return install


async def test_no_pending_reload_returns_without_advancing(
    hass: HomeAssistant, settle
) -> None:
    """Nothing pending: no clock advance, no error."""
    meta = _FakeMeta(0)
    settle(meta)
    await helpers.async_settle_meta_area_reloads(hass)
    assert meta.advances == 0


async def test_reloads_settling_within_the_rounds(hass: HomeAssistant, settle) -> None:
    """Reloads that end after two rounds stop the loop after two advances."""
    meta = _FakeMeta(2)
    settle(meta, _FakeMeta(1))
    await helpers.async_settle_meta_area_reloads(hass)
    assert meta.advances == 2


async def test_reloads_settling_in_the_last_allowed_round(
    hass: HomeAssistant, settle
) -> None:
    """Settling in the last allowed round is success, not an AssertionError."""
    meta = _FakeMeta(helpers._META_RELOAD_ROUNDS)
    settle(meta)
    await helpers.async_settle_meta_area_reloads(hass)
    assert meta.advances == helpers._META_RELOAD_ROUNDS
    assert not meta.reloading


async def test_reloads_that_never_settle_fail_after_the_bound(
    hass: HomeAssistant, settle
) -> None:
    """A reload still pending after the last round fails; the bound is kept."""
    meta = _FakeMeta(None)
    settle(meta)
    with pytest.raises(AssertionError, match="did not settle"):
        await helpers.async_settle_meta_area_reloads(hass)
    assert meta.advances == helpers._META_RELOAD_ROUNDS
    # One round more than allowed would also not be enough: the limit is real.
    late = _FakeMeta(helpers._META_RELOAD_ROUNDS + 1)
    settle(late)
    with pytest.raises(AssertionError, match="did not settle"):
        await helpers.async_settle_meta_area_reloads(hass)
    assert late.advances == helpers._META_RELOAD_ROUNDS
