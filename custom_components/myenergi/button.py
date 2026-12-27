"""Button platform for myenergi."""

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pymyenergi import ZAPPI
from pymyenergi.base_device import BaseDevice

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import MyenergiEntity
from .entity import clear_last_error_signal

# Nothing is sent to the myenergi cloud; nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup button platform."""
    coordinator = entry.runtime_data.devices
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    async_add_devices(
        ClearLastErrorButton(coordinator, device, entry)
        for device in all_devices
        if device.kind == ZAPPI
    )


class ClearLastErrorButton(MyenergiEntity, ButtonEntity):
    """Clears the "Last error" sensor of a Zappi."""

    _attr_name = "Clear last error"
    _attr_icon = "mdi:notification-clear-all"

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": EntityCategory.DIAGNOSTIC},
        )
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-clear_last_error"
        )

    @override
    async def async_press(self) -> None:
        """Clear the last error."""
        async_dispatcher_send(
            self.hass, clear_last_error_signal(self.config_entry, self.device)
        )
