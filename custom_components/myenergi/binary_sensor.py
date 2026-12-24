"""Sensor platform for myenergi."""

import operator

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.entity import EntityCategory
from pymyenergi import EDDI
from pymyenergi import ZAPPI

from .entity import MyenergiEntity

# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup binary sensor platform."""
    coordinator = entry.runtime_data
    sensors = []
    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    for device in all_devices:
        # Sensors available in all devices
        if device.kind in [ZAPPI]:
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Update available",
                        "prop_name": "update_available",
                        "category": EntityCategory.DIAGNOSTIC,
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Charge when locked",
                        "prop_name": "charge_when_locked",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Locked",
                        "prop_name": "locked",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Lock when plugged in",
                        "prop_name": "lock_when_pluggedin",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Lock when unplugged",
                        "prop_name": "lock_when_unplugged",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Manual boost",
                        "prop_name": "bsm",
                        "icon": "mdi:ev-station",
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Smart boost",
                        "prop_name": "bss",
                        "icon": "mdi:ev-station",
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Timed boost",
                        "prop_name": "bst",
                        "icon": "mdi:ev-station",
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Plugged in",
                        "prop_name": "plugged_in",
                        "device_class": BinarySensorDeviceClass.PLUG,
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Charging",
                        "prop_name": "is_charging",
                        "device_class": BinarySensorDeviceClass.BATTERY_CHARGING,
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(ZappiProblemBinarySensor(coordinator, device, entry))
        if device.kind == EDDI:
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Relay 1",
                        "prop_name": "r1a",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
            sensors.append(
                MyenergiBinarySensor(
                    coordinator,
                    device,
                    entry,
                    {
                        "name": "Relay 2",
                        "prop_name": "r2a",
                        "icon": None,
                        "attrs": {},
                    },
                )
            )
    async_add_devices(sensors)


class MyenergiBinarySensor(MyenergiEntity, BinarySensorEntity):
    """myenergi Binary Sensor class."""

    def __init__(self, coordinator, device, config_entry, meta):
        super().__init__(coordinator, device, config_entry, meta)
        self._attr_device_class = meta.get("device_class")

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-{self.meta['prop_name']}"

    @property
    def is_on(self):
        """Return the state of the sensor."""
        value = operator.attrgetter(self.meta["prop_name"])(self.device)
        return value

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return self.meta["icon"]


class ZappiProblemBinarySensor(MyenergiBinarySensor):
    """On while the Zappi reports a fault."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {
                "name": "Problem",
                "prop_name": "problem",
                "device_class": BinarySensorDeviceClass.PROBLEM,
                "category": EntityCategory.DIAGNOSTIC,
                "icon": None,
                "attrs": {},
            },
        )

    @property
    def is_on(self) -> bool | None:
        """Return whether there is a fault, or None when the Zappi does not say."""
        if self.device.zsh is None:
            return None
        return self.device.fault is not None
