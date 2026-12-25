"""Sensor platform for myenergi."""

from homeassistant.components.number import NumberEntity
from homeassistant.const import PERCENTAGE
from homeassistant.helpers.entity import EntityCategory

from .entity import MyenergiEntity
from .entity import cannot_run
from .setting import MyenergiSettingEntity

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
    devices: list[NumberEntity] = []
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


class MyenergiSettingNumber(MyenergiSettingEntity, NumberEntity):
    """A number that shows the chosen value until the device reports it."""

    @property
    def native_value(self) -> int | None:
        """Return the state of the number."""
        value: int | None = self.shown_value
        return value

    async def async_set_native_value(self, value: float) -> None:
        """Change the value."""
        await self.async_choose(int(value))


class HeaterPriorityNumber(MyenergiSettingNumber):
    """myenergi Sensor class."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Heater priority"
    _attr_native_min_value = 1
    _attr_native_max_value = 2
    _attr_native_step = 1

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-heater_priority"
        )

    @property
    def reported_value(self):
        """Return the value the device reports."""
        return self.device.heater_priority

    def set_command(self, value):
        """Return the command that sets the value."""
        return self.device.set_heater_priority(f"heater{value}")


class DevicePriorityNumber(MyenergiSettingNumber):
    """myenergi number class."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Device priority"
    _attr_icon = "mdi:sort-numeric-variant"
    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_native_step = 1

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-device_priority"
        )

    @property
    def reported_value(self):
        """Return the value the device reports."""
        return self.device.priority

    def set_command(self, value):
        """Return the command that sets the value."""
        return self.device.set_priority(value)


class MinimumGreenLevelNumber(MyenergiSettingNumber):
    """myenergi Sensor class."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Minimum green level"
    _attr_icon = "mdi:leaf"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-minimum_green_level"
        )

    @property
    def reported_value(self):
        """Return the value the device reports."""
        level = self.device.minimum_green_level
        # pymyenergi gives -1 when the Zappi sends no level
        return None if level == -1 else level

    def set_command(self, value):
        """Return the command that sets the value."""
        return self.device.set_minimum_green_level(value)


class TargetChargePercentSlider(MyenergiEntity, NumberEntity):
    """Charge target of the Libbi battery"""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Charge target"
    _attr_icon = "mdi:percent"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-Charge-Target"
        )

    @property
    def _usable_wh(self):
        """Return the usable battery capacity in Wh, or 0 when unknown."""
        return (self.device.battery_size or 0) * 1000 * LIBBI_USABLE_CAPACITY_FACTOR

    @property
    def native_value(self):
        """Return the current charge target as a percentage of usable capacity."""
        charge_target = self.device.charge_target
        if not self._usable_wh or charge_target is None:
            return None
        return round(charge_target * 1000 / self._usable_wh * 100)

    async def async_set_native_value(self, value: float) -> None:
        """Set a new charge target percentage (converted to Wh of usable capacity)."""
        if not self._usable_wh:
            raise cannot_run("not_supported")
        target_wh = round(value / 100 * self._usable_wh)
        await self.send_command(
            self.device.set_charge_target(target_wh), ignored="needs_app_login"
        )
