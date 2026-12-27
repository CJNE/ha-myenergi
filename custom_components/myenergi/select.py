"""Select platform for myenergi, and the actions on a device, which target a select."""

import datetime
import logging
from collections.abc import Awaitable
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
from pymyenergi.eddi import BOOST_TARGETS
from pymyenergi.eddi import EDDI_MODES
from pymyenergi.eddi import Eddi
from pymyenergi.libbi import LIBBI_MODES
from pymyenergi.libbi import Libbi

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .entity import cannot_run
from .setting import MyenergiSettingDescription
from .setting import MyenergiSettingEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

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

    def _device_command(self, name: str) -> Callable[..., Awaitable[Any]]:
        """Return the device's command; the action may target another kind of device."""
        command: Callable[..., Awaitable[Any]] | None = getattr(self.device, name, None)
        if command is None:
            raise cannot_run("not_supported")
        return command

    async def start_boost(self, amount: int) -> None:
        """Start boost."""
        _LOGGER.debug("Start boost called, amount %s", amount)
        start = self._device_command("start_boost")
        await self.send_command(start(amount), ignored="boost_needs_eco")

    async def start_eddi_boost(self, target: str, time: int) -> None:
        """Start eddi boost."""
        _LOGGER.debug("Start eddi boost called, time %s target %s", time, target)
        boost = self._device_command("manual_boost")
        if target.lower().replace(" ", "") not in BOOST_TARGETS:
            raise cannot_run("unknown_boost_target", target=target)
        await self.send_command(boost(target, time))

    async def start_smart_boost(self, amount: int, when: datetime.time) -> None:
        """Start smart boost."""
        _LOGGER.debug("Start smart boost called, amount %s when %s", amount, when)
        start = self._device_command("start_smart_boost")
        await self.send_command(start(amount, f"{when:%H%M}"))

    async def stop_boost(self) -> None:
        """Stop boost."""
        _LOGGER.debug("Stop boost called")
        await self.send_command(self._device_command("stop_boost")())

    async def unlock(self) -> None:
        """Unlock."""
        _LOGGER.debug("unlock called")
        await self.send_command(self._device_command("unlock")())

    async def libbi_set_charge_target(self, chargetarget: int) -> None:
        """Set libbi charge target."""
        _LOGGER.debug("Setting libbi charge target to %s Wh", chargetarget)
        set_target = self._device_command("set_charge_target")
        await self.send_command(set_target(chargetarget), ignored="needs_app_login")
