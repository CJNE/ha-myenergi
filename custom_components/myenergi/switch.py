"""Switch platform for myenergi."""

import logging
from dataclasses import dataclass
from dataclasses import replace
from typing import Any
from typing import override

from homeassistant.components.switch import SwitchEntity
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.base_device import BaseDevice

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import MyenergiEntity
from .setting import MyenergiSettingDescription
from .setting import MyenergiSettingEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class MyenergiSwitchDescription(MyenergiSettingDescription, SwitchEntityDescription):
    """Describe a setting that is on or off."""


POWERED_BY_LIBBI = MyenergiSwitchDescription(
    key="battery_discharge_enabled",
    name="Powered by Libbi",
    icon="mdi:home-battery",
    value_fn=lambda zappi: zappi.battery_discharge_enabled,
    set_fn=lambda zappi, enabled: zappi.set_battery_discharge(enabled),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup switch platform."""
    coordinator = entry.runtime_data.devices
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    # Of no use without a Libbi, so it starts disabled then
    powered_by_libbi = replace(
        POWERED_BY_LIBBI,
        entity_registry_enabled_default=any(
            device.kind == LIBBI for device in all_devices
        ),
    )
    switches: list[SwitchEntity] = []
    for device in all_devices:
        if device.kind == LIBBI:
            switches.append(ChargeFromGridSwitch(coordinator, device, entry))
        elif device.kind == ZAPPI and powered_by_libbi.value_fn(device) is not None:
            switches.append(
                MyenergiSettingSwitch(coordinator, device, entry, powered_by_libbi)
            )
    async_add_devices(switches)


class MyenergiSettingSwitch(MyenergiSettingEntity, SwitchEntity):
    """A switch that shows the choice until the device reports it."""

    entity_description: MyenergiSwitchDescription

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the setting is on."""
        value: bool | None = self.shown_value
        return value

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self.async_choose(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self.async_choose(False)


class ChargeFromGridSwitch(MyenergiEntity, SwitchEntity):
    """Lets a Libbi charge from the grid.

    Not a setting like the others: it goes through the app server, which does not
    tell what became of a command.
    """

    _attr_name = "Charging from the grid"
    _attr_icon = "mdi:transmission-tower-import"

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(coordinator, device, config_entry, "charge_from_grid")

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
