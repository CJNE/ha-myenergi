"""Switch platform for myenergi."""

import logging
import operator

from homeassistant.components.switch import SwitchEntity
from pymyenergi import LIBBI

from .entity import MyenergiEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup switch platform."""
    coordinator = entry.runtime_data.devices
    sensors = []

    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    for device in all_devices:
        if device.kind == LIBBI:
            sensors.append(
                MyenergiSwitch(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Charging from the grid",
                        "prop_name": "charge_from_grid",
                        "icon": "mdi:transmission-tower-import",
                        "update_func": "set_charge_from_grid",
                        "attrs": {},
                    },
                )
            )
    async_add_devices(sensors)


class MyenergiSwitch(MyenergiEntity, SwitchEntity):
    """myenergi Switch class."""

    def __init__(self, coordinator, device, config_entry, meta):
        super().__init__(coordinator, device, config_entry, meta)
        self._attr_name = meta["name"]
        self._attr_icon = meta["icon"]
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-{meta['prop_name']}"
        )

    @property
    def is_on(self):
        """Return the state of the sensor."""
        value = operator.attrgetter(self.meta["prop_name"])(self.device)
        return value

    async def async_turn_on(self, **kwargs):
        """Turn the entity on."""
        _LOGGER.debug("libbi charging from grid is now ON")
        await self.send_command(
            operator.methodcaller(self.meta["update_func"], True)(self.device),
            ignored="needs_app_login",
        )

    async def async_turn_off(self, **kwargs):
        """Turn the entity off."""
        _LOGGER.debug("libbi charging from grid is now OFF")
        await self.send_command(
            operator.methodcaller(self.meta["update_func"], False)(self.device),
            ignored="needs_app_login",
        )
