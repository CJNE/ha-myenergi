"""Binary sensor platform for myenergi."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from typing import override

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor import BinarySensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from pymyenergi import EDDI
from pymyenergi import ZAPPI
from pymyenergi.base_device import BaseDevice
from pymyenergi.zappi import Zappi

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import MyenergiEntity
from .entity import MyenergiHubEntity
from .entity import MyenergiTariffEntity
from .entity import last_seen

# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0

# A device that has not reported for this long is disconnected. A working Zappi
# reports every 20 seconds or so, but was once seen to skip 6 minutes.
MAX_SILENCE = timedelta(minutes=10)


@dataclass(frozen=True, kw_only=True)
class MyenergiBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a binary sensor of a device."""

    # Reads the value; by default the attribute named like the key
    value_fn: Callable[[Any], bool | int | None] | None = None


def _has_fault(zappi: Zappi) -> bool | None:
    """Return whether there is a fault, or None when the Zappi does not say."""
    return None if zappi.zsh is None else zappi.fault is not None


ZAPPI_SENSORS = (
    MyenergiBinarySensorDescription(
        key="update_available",
        translation_key="update_available",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    MyenergiBinarySensorDescription(
        key="charge_when_locked", translation_key="charge_when_locked"
    ),
    MyenergiBinarySensorDescription(key="locked", translation_key="locked"),
    MyenergiBinarySensorDescription(
        key="lock_when_pluggedin", translation_key="lock_when_pluggedin"
    ),
    MyenergiBinarySensorDescription(
        key="lock_when_unplugged", translation_key="lock_when_unplugged"
    ),
    MyenergiBinarySensorDescription(key="bsm", translation_key="manual_boost"),
    MyenergiBinarySensorDescription(key="bss", translation_key="smart_boost"),
    MyenergiBinarySensorDescription(key="bst", translation_key="timed_boost"),
    MyenergiBinarySensorDescription(
        key="plugged_in",
        translation_key="plugged_in",
        device_class=BinarySensorDeviceClass.PLUG,
    ),
    MyenergiBinarySensorDescription(
        key="is_charging",
        translation_key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    ),
    MyenergiBinarySensorDescription(
        key="problem",
        translation_key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_has_fault,
    ),
)

EDDI_SENSORS = (
    MyenergiBinarySensorDescription(key="r1a", translation_key="relay_1"),
    MyenergiBinarySensorDescription(key="r2a", translation_key="relay_2"),
)

# The binary sensors that only one kind of device has
SENSORS_PER_KIND = {ZAPPI: ZAPPI_SENSORS, EDDI: EDDI_SENSORS}

CONNECTION = MyenergiBinarySensorDescription(
    key="connection",
    translation_key="connection",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup binary sensor platform."""
    coordinator = entry.runtime_data.devices
    tariff = entry.runtime_data.tariff
    sensors: list[BinarySensorEntity] = [
        CloudConnectionBinarySensor(coordinator, entry)
    ]
    # Don't cause a refresh when fetching sensors
    for device in await coordinator.client.get_devices("all", False):
        sensors.append(
            DeviceConnectionBinarySensor(coordinator, device, entry, CONNECTION)
        )
        sensors += [
            MyenergiBinarySensor(coordinator, device, entry, description)
            for description in SENSORS_PER_KIND.get(device.kind, ())
        ]
    if tariff is not None:
        sensors.append(
            TomorrowPricesBinarySensor(
                tariff,
                entry,
                coordinator.client.serial_number,
                coordinator.client.site_name,
                "tomorrow_prices",
            )
        )
    async_add_devices(sensors)


class CloudConnectionBinarySensor(MyenergiHubEntity, BinarySensorEntity):
    """On while the myenergi cloud answers the polls."""

    _attr_translation_key = "cloud_connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(coordinator, config_entry)
        hub_serial = coordinator.client.serial_number
        self._attr_unique_id = (
            f"{config_entry.entry_id}-hub-{hub_serial}-cloud_connection"
        )

    @property
    @override
    def available(self) -> bool:
        """Stay available in an outage, to show it."""
        return True

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the last poll succeeded."""
        return self.coordinator.last_update_success


class TomorrowPricesBinarySensor(MyenergiTariffEntity, BinarySensorEntity):
    """On when the prices of tomorrow are known."""

    @property
    @override
    def is_on(self) -> bool:
        """Return True if myenergi has published tomorrow's prices."""
        tomorrow = dt_util.now().date() + timedelta(days=1)
        return bool(self.coordinator.prices(tomorrow))


class MyenergiBinarySensor(MyenergiEntity, BinarySensorEntity):
    """A binary sensor of one device."""

    entity_description: MyenergiBinarySensorDescription

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
        description: MyenergiBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, device, config_entry, description.key)
        self.entity_description = description

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state of the sensor."""
        description = self.entity_description
        if description.value_fn:
            value = description.value_fn(self.device)
        else:
            value = getattr(self.device, description.key)
        # Some flags come as 0 or 1
        return None if value is None else bool(value)


class DeviceConnectionBinarySensor(MyenergiBinarySensor):
    """On while the device keeps reporting to the myenergi cloud."""

    @property
    @override
    def available(self) -> bool:
        """Also show a device that is gone; only an outage hides the answer."""
        return self.coordinator.last_update_success

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the last report is recent, or None without its time."""
        seen = last_seen(self.device)
        return None if seen is None else dt_util.utcnow() - seen < MAX_SILENCE
