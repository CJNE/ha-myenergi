"""Switch platform for myenergi."""

import logging
import operator

from homeassistant.components.switch import SwitchEntity
from pymyenergi import LIBBI
from pymyenergi import ZAPPI

from .entity import MyenergiEntity
from .setting import MyenergiSettingEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup switch platform."""
    coordinator = entry.runtime_data
    sensors: list[SwitchEntity] = []

    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    has_libbi = any(device.kind == LIBBI for device in all_devices)
    for device in all_devices:
        if device.kind == ZAPPI and device.battery_discharge_enabled is not None:
            sensors.append(ZappiLibbiSwitch(coordinator, device, entry, has_libbi))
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


class ZappiLibbiSwitch(MyenergiSettingEntity, SwitchEntity):
    """Whether a Libbi may supply this Zappi."""

    _attr_name = "Powered by Libbi"
    _attr_icon = "mdi:home-battery"

    def __init__(self, coordinator, device, config_entry, has_libbi):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-battery_discharge_enabled"
        )
        # Of no use without a Libbi, so it starts disabled then
        self._attr_entity_registry_enabled_default = has_libbi

    @property
    def reported_value(self):
        """Return what the Zappi reports."""
        return self.device.battery_discharge_enabled

    def set_command(self, value):
        """Return the command that turns it on or off."""
        return self.device.set_battery_discharge(value)

    @property
    def is_on(self):
        """Return the chosen value while it is on its way, else the reported one."""
        return self.shown_value

    async def async_turn_on(self, **kwargs):
        """Let the Libbi supply the Zappi."""
        await self.async_choose(True)

    async def async_turn_off(self, **kwargs):
        """Do not let the Libbi supply the Zappi."""
        await self.async_choose(False)
