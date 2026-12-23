"""Sensor platform for myenergi."""

from homeassistant.components.number import NumberEntity
from homeassistant.helpers.entity import EntityCategory

from .entity import MyenergiEntity

ENTITY_CATEGORY_CONFIG = EntityCategory.CONFIG

# The myenergi app shows the charge target as a percentage of the usable
# capacity, which is less than the battery size (mbc) the Libbi reports.
# A 20 kWh Libbi (mbc 20400) has 18400 Wh usable. Not yet confirmed on a 10 kWh
# Libbi; the factor is assumed to be the same.
LIBBI_USABLE_CAPACITY_FACTOR = 92 / 102

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup number platform."""
    coordinator = entry.runtime_data
    devices = []
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    for device in all_devices:
        # Zappi only numbers
        if device.kind == "zappi":
            devices.append(MinimumGreenLevelNumber(coordinator, device, entry))
            devices.append(DevicePriorityNumber(coordinator, device, entry))
        elif device.kind == "eddi":
            devices.append(HeaterPriorityNumber(coordinator, device, entry))
            devices.append(DevicePriorityNumber(coordinator, device, entry))
        elif device.kind == "libbi":
            devices.append(DevicePriorityNumber(coordinator, device, entry))
            devices.append(TargetChargePercentSlider(coordinator, device, entry))
    async_add_devices(devices)


class HeaterPriorityNumber(MyenergiEntity, NumberEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": ENTITY_CATEGORY_CONFIG},
        )

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-heater_priority"
        )

    @property
    def entity_category(self):
        return self.meta["category"]

    @property
    def name(self):
        """Return the name of the sensor."""
        return "Heater Priority"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.device.heater_priority

    async def async_set_native_value(self, value: float) -> None:
        """Change the selected option."""
        await self.send_command(
            self.device.set_heater_priority(f"heater{int(value)}"),
            setting="heater priority",
            requested=value,
            reported=lambda: self.native_value,
        )
        self.async_schedule_update_ha_state()

    @property
    def native_min_value(self):
        return 1

    @property
    def native_max_value(self):
        return 2

    @property
    def native_step(self):
        return 1


class DevicePriorityNumber(MyenergiEntity, NumberEntity):
    """myenergi number class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": ENTITY_CATEGORY_CONFIG},
        )

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-device_priority"
        )

    @property
    def name(self):
        """Return the name of the sensor."""
        return "Device Priority"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.device.priority

    async def async_set_native_value(self, value: float) -> None:
        """Change the selected option."""
        await self.send_command(
            self.device.set_priority(int(value)),
            setting="device priority",
            requested=value,
            reported=lambda: self.native_value,
        )
        self.async_schedule_update_ha_state()

    @property
    def icon(self):
        """Return the icon of the select."""
        return "mdi:sort-numeric-variant"

    @property
    def native_min_value(self):
        return 1

    @property
    def native_max_value(self):
        return 10

    @property
    def native_step(self):
        return 1


class MinimumGreenLevelNumber(MyenergiEntity, NumberEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": ENTITY_CATEGORY_CONFIG},
        )

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-minimum_green_level"

    @property
    def name(self):
        """Return the name of the sensor."""
        return "Minimum Green Level"

    @property
    def icon(self):
        """Return the icon of the select."""
        return "mdi:leaf"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.device.minimum_green_level

    async def async_set_native_value(self, value: float) -> None:
        """Change the selected option."""
        await self.send_command(
            self.device.set_minimum_green_level(int(value)),
            setting="minimum green level",
            requested=value,
            reported=lambda: self.native_value,
        )
        self.async_schedule_update_ha_state()

    @property
    def native_min_value(self):
        return 0

    @property
    def native_max_value(self):
        return 100

    @property
    def native_step(self):
        return 1


class TargetChargePercentSlider(MyenergiEntity, NumberEntity):
    """Charge Target"""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": ENTITY_CATEGORY_CONFIG},
        )

    @property
    def unique_id(self):
        """Return a unique ID for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-Charge-Target"

    @property
    def name(self):
        """Return the name of the slider."""
        return "Charge Target (%)"

    @property
    def _usable_wh(self):
        """Return the usable battery capacity in Wh, or 0 when unknown."""
        return self.device.battery_size * 1000 * LIBBI_USABLE_CAPACITY_FACTOR

    @property
    def native_value(self):
        """Return the current charge target as a percentage of usable capacity."""
        charge_target = self.device.charge_target
        if not self._usable_wh or charge_target is None:
            return None
        return round(charge_target * 1000 / self._usable_wh * 100)

    async def async_set_native_value(self, value: float) -> None:
        """Set a new charge target percentage (converted to Wh of usable capacity)."""
        if self._usable_wh:
            target_wh = round(value / 100 * self._usable_wh)
            await self.send_command(
                self.device.set_charge_target(target_wh),
                ignored="needs_app_login",
                setting="charge target",
                requested=value,
                reported=lambda: self.native_value,
                hub_command=False,
            )
            self.async_schedule_update_ha_state()

    @property
    def icon(self):
        """Return the icon representing the slider."""
        return "mdi:percent"

    @property
    def native_min_value(self):
        return 0

    @property
    def native_max_value(self):
        return 100

    @property
    def native_step(self):
        return 5
