"""Platform file for Adaptive Area's switch entities."""

from collections.abc import Collection
from functools import partial
import logging
from typing import Any

from homeassistant.components.group.switch import SwitchGroup
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    EntityCategory,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.global_entities import (
    KIND_CLIMATE_CONTROL,
    area_provides,
)
from custom_components.adaptive_areas.const import (
    DEFAULT_LIGHT_GROUP_ACT_ON,
    DEFAULT_SWITCH_GROUP_INVERSE_ACTION,
    EMPTY_STRING,
    LIGHT_GROUP_ACT_ON_DARK_CHANGE,
    LIGHT_GROUP_ACT_ON_EXTENDED_CHANGE,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    LIGHT_GROUP_ACT_ON_SLEEP_CHANGE,
    LIGHT_GROUP_ACT_ON_STATE_CHANGE,
    SIGNAL_LIGHT_CONTROL_CHANGED,
    SWITCH_GROUP_ACTION,
    SWITCH_GROUP_ACTION_TURN_ON,
    SWITCH_GROUP_ACT_ON,
    SWITCH_GROUP_CATEGORIES,
    SWITCH_GROUP_DEFAULT_ICON,
    SWITCH_GROUP_ICONS,
    SWITCH_GROUP_INVERSE_ACTION,
    SWITCH_GROUP_STATES,
    AreaStates,
    AdaptiveAreasFeatureInfoLightGroups,
    AdaptiveAreasFeatureInfoSwitchGroups,
    AdaptiveAreasFeatures,
    SwitchGroupCategory,
)
from custom_components.adaptive_areas.helpers.sources import (
    configured_entity_usable,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.switch.base import SwitchBase
from custom_components.adaptive_areas.switch.climate_control import ClimateControlSwitch
from custom_components.adaptive_areas.switch.fan_control import FanControlSwitch
from custom_components.adaptive_areas.switch.group_control import (
    SwitchGroupController,
)
from custom_components.adaptive_areas.switch.media_player_control import (
    MediaPlayerControlSwitch,
)
from custom_components.adaptive_areas.switch.presence_hold import PresenceHoldSwitch
from custom_components.adaptive_areas.util import cleanup_removed_entries
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry

_LOGGER = logging.getLogger(__name__)


# Entities of this platform are event driven (no polling, no coordinator) and own no
# device or service connection. Limiting concurrent actions would only queue unrelated
# Areas and could deadlock a group that forwards to another Adaptive Areas entity.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the area switch config entry."""
    for area in get_runtime_areas_for_entry(hass, config_entry):
        await _async_setup_area(hass, area, async_add_entities)


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up switches for one runtime Area."""

    switch_entities: list[Entity] = []

    if area.has_feature(AdaptiveAreasFeatures.PRESENCE_HOLD) and not area.is_meta():
        try:
            switch_entities.append(PresenceHoldSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error(
                "%s: Error loading presence hold switch: %s", area.name, str(e)
            )

    if area.has_feature(AdaptiveAreasFeatures.LIGHT_GROUPS) and not area.is_meta():
        try:
            switch_entities.append(LightControlSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error(
                "%s: Error loading light control switch: %s", area.name, str(e)
            )

    if (
        area.has_feature(AdaptiveAreasFeatures.MEDIA_PLAYER_GROUPS)
        and not area.is_meta()
    ):
        try:
            switch_entities.append(MediaPlayerControlSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error(
                "%s: Error loading media player control switch: %s", area.name, str(e)
            )

    if area.has_feature(AdaptiveAreasFeatures.FAN_GROUPS) and not area.is_meta():
        try:
            switch_entities.append(FanControlSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error("%s: Error loading fan control switch: %s", area.name, str(e))

    if area.has_feature(AdaptiveAreasFeatures.SWITCH_GROUPS) and not area.is_meta():
        try:
            switch_entities.extend(_build_switch_groups(area))
            switch_entities.append(SwitchGroupControlSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error("%s: Error loading switch groups: %s", area.name, str(e))

    if area.has_feature(AdaptiveAreasFeatures.CLIMATE_CONTROL) and area_provides(
        area, KIND_CLIMATE_CONTROL
    ):
        try:
            switch_entities.append(ClimateControlSwitch(area))
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error(
                "%s: Error loading climate control switch: %s", area.name, str(e)
            )

    if switch_entities:
        async_add_entities(switch_entities)

    if SWITCH_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, switch_entities, area.adaptive_entities[SWITCH_DOMAIN]
        )


class LightControlSwitch(SwitchBase):
    """Switch to enable/disable light control.

    While added to Home Assistant, the switch is the Area's `light_control_switch`.
    The Area's light groups read it directly and get `SIGNAL_LIGHT_CONTROL_CHANGED`
    when it is added or changes, so no consumer depends on its entity ID.
    """

    feature_info = AdaptiveAreasFeatureInfoLightGroups()
    _attr_entity_category = EntityCategory.CONFIG

    async def async_added_to_hass(self) -> None:
        """Register on the Area once the restored state is known."""
        await super().async_added_to_hass()
        self.area.light_control_switch = self
        self.async_on_remove(self._async_unregister)
        async_dispatcher_send(self.hass, SIGNAL_LIGHT_CONTROL_CHANGED, self.area.id)

    @callback
    def _async_unregister(self) -> None:
        """Release the Area reference; a newer instance keeps its own."""
        if getattr(self.area, "light_control_switch", None) is self:
            self.area.light_control_switch = None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable light control; the Area's groups evaluate the current state."""
        was_on = self.is_on
        await super().async_turn_on(**kwargs)
        if not was_on:
            async_dispatcher_send(self.hass, SIGNAL_LIGHT_CONTROL_CHANGED, self.area.id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable light control."""
        was_on = self.is_on
        await super().async_turn_off(**kwargs)
        if was_on:
            async_dispatcher_send(self.hass, SIGNAL_LIGHT_CONTROL_CHANGED, self.area.id)


class SwitchGroupControlSwitch(SwitchBase):
    """Switch to enable/disable switch group automation."""

    feature_info = AdaptiveAreasFeatureInfoSwitchGroups()
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize switch group control."""
        super().__init__(area, translation_key="switch_group_control")


def _build_switch_groups(area: AdaptiveArea) -> list[AreaSwitchGroup]:
    """Build switch group entities for a regular area."""
    controller = SwitchGroupController(area)
    switch_groups: list[AreaSwitchGroup] = []
    child_groups: list[AreaSwitchGroup] = []
    assigned_switches: list[str] = []

    for category in SWITCH_GROUP_CATEGORIES:
        category_switches = [
            switch_entity
            for switch_entity in area.feature_config(
                AdaptiveAreasFeatures.SWITCH_GROUPS
            ).get(category, {})
            # An explicit selection is not limited to the Home Assistant Area.
            if configured_entity_usable(area.hass, area.config, switch_entity)
        ]
        if not category_switches:
            continue

        switch_group = AreaSwitchGroup(area, controller, category_switches, category)
        switch_groups.append(switch_group)
        child_groups.append(switch_group)
        assigned_switches.extend(category_switches)

    unique_assigned_switches = list(dict.fromkeys(assigned_switches))
    if unique_assigned_switches:
        switch_groups.append(
            AreaSwitchGroup(
                area,
                controller,
                unique_assigned_switches,
                category=SwitchGroupCategory.ALL,
                child_groups=child_groups,
            )
        )

    return switch_groups


class AdaptiveSwitchGroup(AdaptiveEntity, SwitchGroup):
    """Switch Group base entity."""

    feature_info = AdaptiveAreasFeatureInfoSwitchGroups()

    def __init__(
        self,
        area: AdaptiveArea,
        entities: list[str],
        translation_key: str | None = None,
    ) -> None:
        """Init base switch group."""
        self._group_entities = entities
        AdaptiveEntity.__init__(
            self,
            area,
            domain=SWITCH_DOMAIN,
            translation_key=translation_key,
        )
        SwitchGroup.__init__(
            self,
            entity_ids=entities,
            name=EMPTY_STRING,
            unique_id=self.unique_id,
            mode=False,
        )
        delattr(self, "_attr_name")


class AreaSwitchGroup(AdaptiveSwitchGroup):
    """Adaptive Area switch group with optional area-state automation."""

    def __init__(
        self,
        area: AdaptiveArea,
        controller: SwitchGroupController,
        entities: list[str],
        category: str | None = None,
        child_groups: list[AreaSwitchGroup] | None = None,
    ) -> None:
        """Initialize switch group."""
        translation_key = (
            "switch_group" if category == SwitchGroupCategory.ALL else category
        )
        AdaptiveSwitchGroup.__init__(
            self, area, entities, translation_key=translation_key
        )

        self._child_groups = child_groups or []
        self.category = category
        self.assigned_states = []
        self.act_on = []
        self.action = SWITCH_GROUP_ACTION_TURN_ON
        self.inverse_action = DEFAULT_SWITCH_GROUP_INVERSE_ACTION
        self.controlling = True
        self.area_controller = controller
        # On/off changes of this group that commands will cause, in order, each
        # with the time until which it is waited for and the command behind it.
        self._expected: list[tuple[str, float, int]] = []
        # Until this time any on/off change is one the own commands can cause.
        self._any_expected_until = 0.0

        self._icon = SWITCH_GROUP_DEFAULT_ICON
        if self.category and self.category != SwitchGroupCategory.ALL:
            self._icon = SWITCH_GROUP_ICONS.get(
                self.category, SWITCH_GROUP_DEFAULT_ICON
            )

        if self.category and self.category != SwitchGroupCategory.ALL:
            feature_config = area.feature_config(AdaptiveAreasFeatures.SWITCH_GROUPS)
            self.assigned_states = feature_config.get(
                SWITCH_GROUP_STATES[self.category], []
            )
            self.act_on = feature_config.get(
                SWITCH_GROUP_ACT_ON[self.category], DEFAULT_LIGHT_GROUP_ACT_ON
            )
            self.act_on = self._normalize_act_on(self.act_on)
            self.action = feature_config.get(
                SWITCH_GROUP_ACTION[self.category], SWITCH_GROUP_ACTION_TURN_ON
            )
            self.inverse_action = bool(
                feature_config.get(
                    SWITCH_GROUP_INVERSE_ACTION[self.category],
                    DEFAULT_SWITCH_GROUP_INVERSE_ACTION,
                )
            )
        elif self.category == SwitchGroupCategory.ALL:
            # The combined group never switches a member off on its own when a
            # category group opted out of the opposite action.
            self.inverse_action = all(
                child.inverse_action for child in self._child_groups
            )

        self._attr_extra_state_attributes["switches"] = self._group_entities
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self._attr_extra_state_attributes["action"] = self.action
        self._attr_extra_state_attributes["inverse_action"] = self.inverse_action
        self._attr_extra_state_attributes["held_switches"] = []
        self._attr_extra_state_attributes["conflicting_switches"] = []

        if self.category == SwitchGroupCategory.ALL:
            self._attr_extra_state_attributes["child_ids"] = []

    @property
    def icon(self) -> str:
        """Return icon."""
        return self._icon

    async def async_added_to_hass(self) -> None:
        """Restore state and setup listeners."""
        last_state = await self.async_get_last_state()
        if last_state and "controlling" in last_state.attributes:
            self.controlling = last_state.attributes["controlling"]
            self._attr_extra_state_attributes["controlling"] = self.controlling
            if not self.controlling and self.category != SwitchGroupCategory.ALL:
                self.area_controller.hold_restored()

        await self._setup_listeners()
        await super().async_added_to_hass()
        # A restored manual choice is shown on every group that shares a switch.
        self.area_controller.publish()

        if self.category == SwitchGroupCategory.ALL:
            self._attr_extra_state_attributes["child_ids"] = [
                child_group.entity_id
                for child_group in self._child_groups
                if child_group.entity_id
            ]
            self.schedule_update_ha_state()

    async def _setup_listeners(self, _: Any = None) -> None:
        """Join the Area's controller and watch this group's own state."""
        # Released on removal: a reload must not leave the former group reacting.
        self.async_on_remove(self.area_controller.async_attach(self))
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self.entity_id], self.group_state_changed
            )
        )

    @property
    def members(self) -> list[str]:
        """Return the switches of this group."""
        return self._group_entities

    @property
    def main_state(self) -> str:
        """Return the state the configured action leads to."""
        return STATE_ON if self.action == SWITCH_GROUP_ACTION_TURN_ON else STATE_OFF

    @property
    def opposite_state(self) -> str:
        """Return the state the opposite action leads to."""
        return STATE_OFF if self.main_state == STATE_ON else STATE_ON

    def states_apply(self) -> bool:
        """Whether the group's main action is asked for right now."""
        return self.area.is_occupied() and any(
            self.area.has_state(state) for state in self.assigned_states
        )

    def reacts_to(self, new_states: Collection[str]) -> bool:
        """Whether this change of the Area state triggers the group."""
        return all(
            state not in new_states or trigger in self.act_on
            for state, trigger in (
                (AreaStates.OCCUPIED, LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE),
                (AreaStates.DARK, LIGHT_GROUP_ACT_ON_DARK_CHANGE),
                (AreaStates.EXTENDED, LIGHT_GROUP_ACT_ON_EXTENDED_CHANGE),
                (AreaStates.SLEEP, LIGHT_GROUP_ACT_ON_SLEEP_CHANGE),
            )
        )

    def expect(self, state: str, until: float, command: int) -> None:
        """Remember a change a command is about to cause."""
        self._expected.append((state, until, command))

    def expect_any(self, until: float) -> None:
        """Accept every change while commands in different directions arrive."""
        self._any_expected_until = until

    def forget_expected(self, command: int) -> None:
        """Drop what was expected of a command that did not reach this group."""
        self._expected = [item for item in self._expected if item[2] != command]

    @staticmethod
    def _normalize_act_on(act_on: list[str] | str | None) -> list[str]:
        """Normalize configured triggers and map legacy state trigger."""
        if not act_on:
            return []

        if isinstance(act_on, str):
            act_on = [act_on]

        normalized = []
        for trigger in act_on:
            if trigger == LIGHT_GROUP_ACT_ON_STATE_CHANGE:
                normalized.extend(
                    [
                        LIGHT_GROUP_ACT_ON_DARK_CHANGE,
                        LIGHT_GROUP_ACT_ON_EXTENDED_CHANGE,
                        LIGHT_GROUP_ACT_ON_SLEEP_CHANGE,
                    ]
                )
                continue
            normalized.append(trigger)

        return list(dict.fromkeys(normalized))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the members on; from outside the automation this is a manual choice."""
        await self.area_controller.async_group_command(
            self,
            STATE_ON,
            self._context,
            partial(SwitchGroup.async_turn_on, self, **kwargs),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the members off; from outside the automation this is a manual choice."""
        await self.area_controller.async_group_command(
            self,
            STATE_OFF,
            self._context,
            partial(SwitchGroup.async_turn_off, self, **kwargs),
        )

    def pause_control(self) -> None:
        """Hold this group's switches until the Area is clear."""
        self.controlling = False
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self.schedule_update_ha_state()

    def show(self, held: list[str], conflicting: list[str]) -> None:
        """Publish which members are held or wanted both on and off."""
        values = {"held_switches": held, "conflicting_switches": conflicting}
        if all(self._attr_extra_state_attributes[k] == v for k, v in values.items()):
            return
        self._attr_extra_state_attributes.update(values)
        if self.hass is not None and self.entity_id:
            self.schedule_update_ha_state()

    async def _async_apply_service(self, service: str) -> None:
        """Run an action on this group and report a failure to the caller."""
        await self.area_controller.async_call_group(self, service)

    def is_control_enabled(self) -> bool:
        """Check if switch group automation is enabled."""
        entity_id = resolve_generated_entity_id(
            self.hass,
            AdaptiveAreasFeatureInfoSwitchGroups,
            SWITCH_DOMAIN,
            self.area.slug,
            "switch_group_control",
        )
        switch_entity = self.hass.states.get(entity_id)
        return bool(switch_entity and switch_entity.state.lower() == STATE_ON)

    def reset_control(self) -> None:
        """Reset control status."""
        self.controlling = True
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self.schedule_update_ha_state()

    @callback
    def group_state_changed(self, event: Event[Any]) -> None:
        """Handle manual intervention: somebody else switched the group on or off."""
        old, new = event.data.get("old_state"), event.data.get("new_state")
        switched = (
            old is not None
            and new is not None
            and old.state != new.state
            and {old.state, new.state} <= {STATE_ON, STATE_OFF}
        )
        now = self.hass.loop.time()
        self._expected = [item for item in self._expected if now < item[1]]
        states = [item[0] for item in self._expected]
        own = switched and new.state in states
        if switched and not own and now < self._any_expected_until:
            own = True
        elif own:
            # Earlier expectations were overtaken and will not be reported anymore.
            del self._expected[: states.index(new.state) + 1]

        if not self.area.is_occupied():
            if self.area_controller.restoring:
                # The Area state is still being restored; the controller judges a
                # restored hold at the first Area event after that.
                return
            if self.area_controller.absence_unconfirmed:
                # Free by a timeout nobody measured: no departure, the hold stays.
                return
            self.reset_control()
            self.area_controller.release_manual()
            self.area_controller.publish()
            return

        if self.category == SwitchGroupCategory.ALL:
            self.controlling = any(
                child_group.controlling for child_group in self._child_groups
            )
            self.schedule_update_ha_state()
            return

        if switched and not own:
            self.pause_control()
            self.area_controller.publish()
