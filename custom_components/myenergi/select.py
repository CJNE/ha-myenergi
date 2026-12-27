"""Select platform for myenergi."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.components.select import SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pymyenergi import EDDI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.base_device import BaseDevice
from pymyenergi.eddi import EDDI_MODES
from pymyenergi.eddi import Eddi
from pymyenergi.libbi import LIBBI_MODES
from pymyenergi.libbi import Libbi

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .setting import MyenergiSettingDescription
from .setting import MyenergiSettingEntity

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class MyenergiSelectDescription(MyenergiSettingDescription, SelectEntityDescription):
    """Describe a setting with a fixed list of options."""

    # For options that depend on the device
    options_fn: Callable[[Any], list[str]] | None = None


def _eddi_mode(eddi: Eddi) -> str | None:
    """Return the mode of an Eddi, which only reports a status."""
    status = eddi.status
    if status == "Stopped":
        return "Stopped"
    # A missing status or one without a name does not say which mode the
    # Eddi is in. pymyenergi would read a missing one as "Paused".
    if "sta" not in eddi.data or status is None or status.startswith("Unkn"):
        return None
    return "Normal"


def _libbi_mode(libbi: Libbi) -> str | None:
    """Return the mode; pymyenergi gives "???" for a mode without a name."""
    mode: str = libbi.get_mode_description(libbi.local_mode)
    return None if mode == "???" else mode


# A Harvi has no settings
SELECTS = {
    ZAPPI: (
        MyenergiSelectDescription(
            key="charge_mode",
            name="Charging mode",
            icon="mdi:ev-station",
            options_fn=lambda zappi: zappi.charge_modes,
            value_fn=lambda zappi: zappi.charge_mode,
            set_fn=lambda zappi, option: zappi.set_charge_mode(option),
        ),
        MyenergiSelectDescription(
            key="phase_setting_select",
            translation_key="phase_setting",
            name="Phase switching",
            icon="mdi:ev-station",
            options=["1", "3", "auto"],
            value_fn=lambda zappi: zappi.num_phases or None,
            set_fn=lambda zappi, option: zappi.set_phase_setting(option),
        ),
    ),
    EDDI: (
        MyenergiSelectDescription(
            key="operating_mode",
            name="Operating mode",
            options=EDDI_MODES,
            value_fn=_eddi_mode,
            set_fn=lambda eddi, option: eddi.set_operating_mode(option),
        ),
    ),
    LIBBI: (
        MyenergiSelectDescription(
            key="operating_mode",
            name="Operating mode",
            options=LIBBI_MODES,
            value_fn=_libbi_mode,
            set_fn=lambda libbi, option: libbi.set_operating_mode(option),
        ),
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Setup select platform."""
    coordinator = entry.runtime_data.devices
    # Don't cause a refresh when fetching devices
    devices = await coordinator.client.get_devices("all", False)
    async_add_devices(
        MyenergiSettingSelect(coordinator, device, entry, description)
        for device in devices
        for description in SELECTS.get(device.kind, ())
    )


class MyenergiSettingSelect(MyenergiSettingEntity, SelectEntity):
    """A select that shows the chosen option until the device reports it."""

    entity_description: MyenergiSelectDescription

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
        description: MyenergiSelectDescription,
    ) -> None:
        super().__init__(coordinator, device, config_entry, description)
        if description.options_fn:
            self._attr_options = description.options_fn(device)

    @property
    @override
    def current_option(self) -> str | None:
        """Return the state of the select."""
        option: str | None = self.shown_value
        return option

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.async_choose(option)
