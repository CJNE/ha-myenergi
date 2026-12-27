"""Number platform for myenergi."""

from dataclasses import dataclass
from typing import override

from homeassistant.components.number import NumberEntity
from homeassistant.components.number import NumberEntityDescription
from homeassistant.const import PERCENTAGE
from homeassistant.const import EntityCategory
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pymyenergi import EDDI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.base_device import BaseDevice

from .const import LIBBI_USABLE_CAPACITY_FACTOR
from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import MyenergiEntity
from .entity import cannot_run
from .entity import wants_app_entity
from .setting import MyenergiSettingDescription
from .setting import MyenergiSettingEntity

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1

CHARGE_TARGET = "Charge-Target"


@dataclass(frozen=True, kw_only=True)
class MyenergiNumberDescription(MyenergiSettingDescription, NumberEntityDescription):
    """Describe a setting that is a whole number."""


DEVICE_PRIORITY = MyenergiNumberDescription(
    key="device_priority",
    translation_key="device_priority",
    entity_category=EntityCategory.CONFIG,
    native_min_value=1,
    native_max_value=10,
    native_step=1,
    value_fn=lambda device: device.priority,
    set_fn=lambda device, value: device.set_priority(value),
)
MINIMUM_GREEN_LEVEL = MyenergiNumberDescription(
    key="minimum_green_level",
    translation_key="minimum_green_level",
    entity_category=EntityCategory.CONFIG,
    native_min_value=0,
    native_max_value=100,
    native_step=1,
    value_fn=lambda zappi: zappi.minimum_green_level,
    set_fn=lambda zappi, value: zappi.set_minimum_green_level(value),
)
HEATER_PRIORITY = MyenergiNumberDescription(
    key="heater_priority",
    translation_key="heater_priority",
    entity_category=EntityCategory.CONFIG,
    native_min_value=1,
    native_max_value=2,
    native_step=1,
    value_fn=lambda eddi: eddi.heater_priority,
    set_fn=lambda eddi, value: eddi.set_heater_priority(f"heater{value}"),
)

# A Harvi has no settings
NUMBERS = {
    ZAPPI: (MINIMUM_GREEN_LEVEL, DEVICE_PRIORITY),
    EDDI: (HEATER_PRIORITY, DEVICE_PRIORITY),
    LIBBI: (DEVICE_PRIORITY,),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup number platform."""
    coordinator = entry.runtime_data.devices
    numbers: list[NumberEntity] = []
    # Don't cause a refresh when fetching devices
    for device in await coordinator.client.get_devices("all", False):
        numbers += [
            MyenergiSettingNumber(coordinator, device, entry, description)
            for description in NUMBERS.get(device.kind, ())
        ]
        if device.kind == LIBBI and wants_app_entity(
            hass, entry, Platform.NUMBER, device, CHARGE_TARGET
        ):
            numbers.append(TargetChargePercentSlider(coordinator, device, entry))
    async_add_devices(numbers)


class MyenergiSettingNumber(MyenergiSettingEntity, NumberEntity):
    """A number that shows the chosen value until the device reports it."""

    entity_description: MyenergiNumberDescription

    @property
    @override
    def native_value(self) -> int | None:
        """Return the state of the number."""
        value: int | None = self.shown_value
        return value

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Change the value."""
        await self.async_choose(int(value))


class TargetChargePercentSlider(MyenergiEntity, NumberEntity):
    """Charge target of the Libbi battery.

    Not a setting like the others: it goes through the app server, which does not
    tell what became of a command.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "charge_target"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(coordinator, device, config_entry, CHARGE_TARGET)

    @property
    def _usable_wh(self) -> float:
        """Return the usable battery capacity in Wh, or 0 when unknown."""
        return (self.device.battery_size or 0) * 1000 * LIBBI_USABLE_CAPACITY_FACTOR

    @property
    @override
    def native_value(self) -> int | None:
        """Return the current charge target as a percentage of usable capacity."""
        charge_target: float | None = self.device.charge_target
        if not self._usable_wh or charge_target is None:
            return None
        return round(charge_target * 1000 / self._usable_wh * 100)

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Set a new charge target percentage (converted to Wh of usable capacity)."""
        if not self._usable_wh:
            raise cannot_run("not_supported")
        target_wh = round(value / 100 * self._usable_wh)
        await self.send_command(
            self.device.set_charge_target(target_wh), ignored="needs_app_login"
        )
