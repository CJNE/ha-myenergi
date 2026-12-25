"""Sensor platform for myenergi."""

from homeassistant.components.select import SelectEntity
from pymyenergi.eddi import EDDI_MODES
from pymyenergi.libbi import LIBBI_MODES

from .setting import MyenergiSettingEntity

LIBBI_MODE_NAMES = {"STOP": "Stopped", "BALANCE": "Normal", "DRAIN": "Export"}

ZAPPI_PHASE_SETTING = ["1", "3", "auto"]

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup select platform."""
    coordinator = entry.runtime_data
    devices: list[SelectEntity] = []
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    for device in all_devices:
        # Zappi only selects
        if device.kind == "zappi":
            devices.append(ZappiChargeModeSelect(coordinator, device, entry))
            devices.append(ZappiPhaseSettingSelect(coordinator, device, entry))
        elif device.kind == "eddi":
            devices.append(EddiOperatingModeSelect(coordinator, device, entry))
        elif device.kind == "libbi":
            devices.append(LibbiOperatingModeSelect(coordinator, device, entry))
    async_add_devices(devices)


class MyenergiSettingSelect(MyenergiSettingEntity, SelectEntity):
    """A select that shows the chosen option until the device reports it."""

    @property
    def current_option(self) -> str | None:
        """Return the state of the select."""
        option: str | None = self.shown_value
        return option

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.async_choose(option)


class EddiOperatingModeSelect(MyenergiSettingSelect):
    """myenergi Sensor class."""

    _attr_name = "Operating mode"
    _attr_options = EDDI_MODES

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-operating_mode"
        )

    @property
    def reported_value(self):
        """Return the option the device reports."""
        status = self.device.status
        if status == "Stopped":
            return "Stopped"
        # A missing status or one without a name does not say which mode the
        # Eddi is in. pymyenergi would read a missing one as "Paused".
        if "sta" not in self.device.data or status is None or status.startswith("Unkn"):
            return None
        return "Normal"

    def set_command(self, value):
        """Return the command that selects an option."""
        return self.device.set_operating_mode(value)


class ZappiPhaseSettingSelect(MyenergiSettingSelect):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_icon = "mdi:ev-station"
        self._attr_unique_id = f"{self.config_entry.entry_id}-{self.device.serial_number}-phase_setting_select"
        self._attr_name = "Phase switching"
        self._attr_translation_key = "phase_setting"
        self._attr_options = ZAPPI_PHASE_SETTING

    @property
    def reported_value(self):
        """Return the option the device reports."""
        return self.device.num_phases or None

    def set_command(self, value):
        """Return the command that selects an option."""
        return self.device.set_phase_setting(value)


class ZappiChargeModeSelect(MyenergiSettingSelect):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_icon = "mdi:ev-station"
        self._attr_unique_id = (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-charge_mode"
        )
        self._attr_name = "Charging mode"
        self._attr_options = device.charge_modes

    @property
    def reported_value(self):
        """Return the option the device reports."""
        return self.device.charge_mode

    def set_command(self, value):
        """Return the command that selects an option."""
        return self.device.set_charge_mode(value)


class LibbiOperatingModeSelect(MyenergiSettingSelect):
    """myenergi Sensor class."""

    _attr_name = "Operating mode"
    _attr_options = LIBBI_MODES

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-operating_mode"
        )

    @property
    def reported_value(self):
        """Return the option the device reports."""
        mode = self.device.get_mode_description(self.device.local_mode)
        # pymyenergi gives "???" for a mode without a name
        return None if mode == "???" else mode

    def set_command(self, value):
        """Return the command that selects an option."""
        return self.device.set_operating_mode(value)
