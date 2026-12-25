"""Sensor platform for myenergi."""

import operator
from datetime import timedelta

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.entity import EntityCategory
from homeassistant.util import dt as dt_util
from pymyenergi import EDDI
from pymyenergi import ZAPPI

from .entity import MyenergiAccountEntity
from .entity import MyenergiEntity

# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0


def _sensor(name: str, prop_name: str, icon: str | None = None, **extra) -> dict:
    """Describe a binary sensor that shows one property of a device."""
    return {"name": name, "prop_name": prop_name, "icon": icon, "attrs": {}, **extra}


ZAPPI_SENSORS = (
    _sensor("Update available", "update_available", category=EntityCategory.DIAGNOSTIC),
    _sensor("Charge when locked", "charge_when_locked"),
    _sensor("Locked", "locked"),
    _sensor("Lock when plugged in", "lock_when_pluggedin"),
    _sensor("Lock when unplugged", "lock_when_unplugged"),
    _sensor("Manual boost", "bsm", icon="mdi:ev-station"),
    _sensor("Smart boost", "bss", icon="mdi:ev-station"),
    _sensor("Timed boost", "bst", icon="mdi:ev-station"),
    _sensor("Plugged in", "plugged_in", device_class=BinarySensorDeviceClass.PLUG),
    _sensor(
        "Charging",
        "is_charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    ),
)

EDDI_SENSORS = (
    _sensor("Relay 1", "r1a"),
    _sensor("Relay 2", "r2a"),
)


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup binary sensor platform."""
    coordinator = entry.runtime_data
    sensors: list[BinarySensorEntity] = []
    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    for device in all_devices:
        if device.kind == ZAPPI:
            sensors += [
                MyenergiBinarySensor(coordinator, device, entry, meta)
                for meta in ZAPPI_SENSORS
            ]
            sensors.append(ZappiProblemBinarySensor(coordinator, device, entry))
        if device.kind == EDDI:
            sensors += [
                MyenergiBinarySensor(coordinator, device, entry, meta)
                for meta in EDDI_SENSORS
            ]
    if coordinator.tariff is not None:
        sensors.append(
            TomorrowPricesBinarySensor(
                coordinator.tariff,
                entry,
                coordinator.client.serial_number,
                coordinator.client.site_name,
                "tomorrow_prices",
            )
        )
    async_add_devices(sensors)


class TomorrowPricesBinarySensor(MyenergiAccountEntity, BinarySensorEntity):
    """On when the prices of tomorrow are known."""

    _attr_icon = "mdi:cash-clock"

    @property
    def is_on(self) -> bool:
        """Return True if myenergi has published tomorrow's prices."""
        tomorrow = dt_util.now().date() + timedelta(days=1)
        return bool(self.coordinator.prices(tomorrow))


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
    def is_on(self) -> bool | None:
        """Return the state of the sensor."""
        value = operator.attrgetter(self.meta["prop_name"])(self.device)
        # Some flags come as 0 or 1
        return None if value is None else bool(value)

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
