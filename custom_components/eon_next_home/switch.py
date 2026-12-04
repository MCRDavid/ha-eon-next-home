"""Switch entities for E.ON Next EV Smart Charging."""
from __future__ import annotations

import logging

import aiohttp

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN
from .coordinator import EonNextEVCoordinator

_LOGGER = logging.getLogger(__name__)

# Input type: UpdateBoostChargeInput { deviceId: String!, action: UpdateBoostChargeAction! }
# UpdateBoostChargeAction enum values: BOOST | CANCEL
MUTATION_BOOST_CHARGE = """
mutation BoostCharge($deviceId: String!, $action: UpdateBoostChargeAction!) {
  updateBoostCharge(input: { deviceId: $deviceId, action: $action }) {
    __typename
  }
}
"""


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up E.ON Next EV switch entities."""
    coordinator: EonNextEVCoordinator = hass.data[DOMAIN][entry.entry_id].ev
    async_add_entities([
        EonNextEVBoostChargeSwitch(coordinator),
    ])


class EonNextEVBoostChargeSwitch(CoordinatorEntity[EonNextEVCoordinator], SwitchEntity):
    """Switch that triggers (or cancels) an immediate boost charge.

    ON  = Start a boost charge right now at full charger power.
    OFF = Cancel an active boost and return to smart schedule.
    """

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True
    _attr_name = "Boost Charge"
    _attr_icon = "mdi:battery-charging-100"
    _attr_device_class = SwitchDeviceClass.SWITCH

    # Sources that indicate a boost/manual dispatch is active.
    # "bump-charge" confirmed from live API response.
    BOOST_SOURCES = {"bump-charge", "boost"}

    def __init__(self, coordinator: EonNextEVCoordinator) -> None:
        """Initialise the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.account_number}_boost_charge"
        self._attr_device_info = coordinator.device_info
        # Optimistic state: held between mutation and next coordinator refresh
        self._optimistic_on: bool | None = None

    @property
    def is_on(self) -> bool | None:
        """Return True when a boost charge is active.

        Uses optimistic state immediately after a mutation, then falls back to
        API data once the coordinator refreshes.
        """
        if self._optimistic_on is not None:
            return self._optimistic_on

        if not self.coordinator.data:
            return None

        dispatches = self.coordinator.data.get("plannedDispatches") or []
        return any(
            ((d.get("meta") or {}).get("source") or "").lower() in self.BOOST_SOURCES
            for d in dispatches
        )

    @property
    def assumed_state(self) -> bool:
        """Tell HA we use optimistic state so it renders correctly."""
        return self._optimistic_on is not None

    def _handle_coordinator_update(self) -> None:
        """Clear optimistic state when fresh data arrives."""
        self._optimistic_on = None
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs) -> None:
        """Start a boost charge."""
        self._optimistic_on = True
        self.async_write_ha_state()
        await self._send("BOOST")

    async def async_turn_off(self, **kwargs) -> None:
        """Cancel an active boost charge."""
        self._optimistic_on = False
        self.async_write_ha_state()
        await self._send("CANCEL")

    def _rollback(self) -> None:
        """Drop the optimistic state so the switch shows E.ON's view again."""
        self._optimistic_on = None
        self.async_write_ha_state()

    async def _send(self, action: str) -> None:
        # Raise rather than log, so the UI and any automation calling the
        # service see that E.ON didn't take the change
        verb = "start" if action == "BOOST" else "cancel"
        device_id = self.coordinator.device_id
        if not device_id:
            self._rollback()
            raise HomeAssistantError(
                f"Can't {verb} the boost charge: the EV's device ID isn't known yet"
            )
        try:
            await self.coordinator.async_graphql_mutation(
                MUTATION_BOOST_CHARGE,
                {"deviceId": device_id, "action": action},
            )
        except (HomeAssistantError, aiohttp.ClientError, TimeoutError) as err:
            self._rollback()
            raise HomeAssistantError(f"Couldn't {verb} the boost charge: {err}") from err
        await self.coordinator.async_request_refresh()
