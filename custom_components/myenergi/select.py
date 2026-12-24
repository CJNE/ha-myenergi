"""Sensor platform for myenergi."""

from homeassistant.components.select import SelectEntity
from pymyenergi.eddi import EDDI_MODES
from pymyenergi.libbi import LIBBI_MODES
from pymyenergi.zappi import CHARGE_MODES

from .entity import MyenergiEntity

LIBBI_MODE_NAMES = {"STOP": "Stopped", "BALANCE": "Normal", "DRAIN": "Export"}

ZAPPI_PHASE_SETTING = ["1", "3", "auto"]

# Send one command at a time to the myenergi cloud.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup select platform."""
    coordinator = entry.runtime_data
    devices = []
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


class EddiOperatingModeSelect(MyenergiEntity, SelectEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-operating_mode"
        )

    @property
    def name(self):
        """Return the name of the sensor."""
        return "Operating mode"

    @property
    def current_option(self):
        """Return the state of the sensor."""
        status = self.device.status
        if status == "Stopped":
            return "Stopped"
        # A missing status or one without a name does not say which mode the
        # Eddi is in. pymyenergi would read a missing one as "Paused".
        if "sta" not in self.device.data or status is None or status.startswith("Unkn"):
            return None
        return "Normal"

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.send_command(self.device.set_operating_mode(option))
        self.async_schedule_update_ha_state()

    @property
    def options(self):
        return EDDI_MODES


class ZappiPhaseSettingSelect(MyenergiEntity, SelectEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_icon = "mdi:ev-station"
        self._attr_unique_id = f"{self.config_entry.entry_id}-{self.device.serial_number}-phase_setting_select"
        self._attr_name = "Phase switching"
        self._attr_translation_key = "phase_setting"
        self._attr_options = ZAPPI_PHASE_SETTING

    @property
    def current_option(self):
        """Return the state of the sensor."""
        return self.device.num_phases

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.send_command(self.device.set_phase_setting(option))
        self.async_schedule_update_ha_state()


class ZappiChargeModeSelect(MyenergiEntity, SelectEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)
        self._attr_icon = "mdi:ev-station"
        self._attr_unique_id = (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-charge_mode"
        )
        self._attr_name = "Charging mode"
        self._attr_translation_key = "phase_setting"
        self._attr_options = CHARGE_MODES[1:]

    @property
    def current_option(self):
        """Return the state of the sensor."""
        return self.device.charge_mode

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.send_command(self.device.set_charge_mode(option))
        self.async_schedule_update_ha_state()


class LibbiOperatingModeSelect(MyenergiEntity, SelectEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry):
        super().__init__(coordinator, device, config_entry)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return (
            f"{self.config_entry.entry_id}-{self.device.serial_number}-operating_mode"
        )

    @property
    def name(self):
        """Return the name of the sensor."""
        return "Operating mode"

    @property
    def current_option(self):
        """Return the state of the sensor."""
        return self.device.get_mode_description(self.device.local_mode)

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self.send_command(self.device.set_operating_mode(option))
        self.async_schedule_update_ha_state()

    @property
    def options(self):
        return LIBBI_MODES
