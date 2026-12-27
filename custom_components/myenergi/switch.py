"""Switch platform for myenergi."""

import logging
from typing import Any
from typing import override

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pymyenergi import LIBBI
from pymyenergi.base_device import BaseDevice

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import MyenergiEntity
from .entity import wants_app_entity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1

CHARGE_FROM_GRID = "charge_from_grid"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup switch platform."""
    coordinator = entry.runtime_data.devices
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    async_add_devices(
        ChargeFromGridSwitch(coordinator, device, entry)
        for device in all_devices
        if device.kind == LIBBI
        and wants_app_entity(hass, entry, Platform.SWITCH, device, CHARGE_FROM_GRID)
    )


class ChargeFromGridSwitch(MyenergiEntity, SwitchEntity):
    """Lets a Libbi charge from the grid.

    Not a setting like the others: it goes through the app server, which does not
    tell what became of a command.
    """

    _attr_translation_key = "charge_from_grid"

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(coordinator, device, config_entry, CHARGE_FROM_GRID)

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the Libbi may charge from the grid."""
        value: bool | None = self.device.charge_from_grid
        return value

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let the Libbi charge from the grid."""
        await self._async_set(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the Libbi from charging from the grid."""
        await self._async_set(False)

    async def _async_set(self, charge_from_grid: bool) -> None:
        """Send the choice to the Libbi."""
        _LOGGER.debug("Setting charging from the grid to %s", charge_from_grid)
        await self.send_command(
            self.device.set_charge_from_grid(charge_from_grid),
            ignored="needs_app_login",
        )
