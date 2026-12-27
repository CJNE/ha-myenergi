"""Power and energy of the home and the house, which myenergi does not measure.

"Home" follows the myenergi app. "House" corrects it for the clamps that the app
leaves out, and for a solar sensor of another integration.
"""

import logging
import math
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from typing import Any

import homeassistant.util.dt as dt_util
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistic_during_period
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.const import UnitOfEnergy
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers import sun
from homeassistant.util.unit_conversion import PowerConverter
from pymyenergi import CT_BATTERY
from pymyenergi import LIBBI
from pymyenergi.base_device import MeteredDevice
from pymyenergi.client import MyenergiClient

from .const import CONF_SOLAR_ENERGY_SENSOR
from .const import CONF_SOLAR_POWER_SENSOR

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Clamp types that the library does not count in home power. The myenergi app does.
CT_STORAGE = "Storage"
# The AC cable of a hybrid inverter: solar and battery together
CT_GENERATION_BATTERY = "Generation & Battery"

# Around sunrise and sunset an inverter may be off while the sun is up
INVERTER_START_TIME = timedelta(hours=1)


class House:
    """Calculates the power and today's energy of the home and the house."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: MyenergiClient,
        options: Mapping[str, Any],
    ) -> None:
        """Remember where the values come from."""
        self._hass = hass
        self._client = client
        self._solar_power_sensor: str | None = options.get(CONF_SOLAR_POWER_SENSOR)
        self._solar_energy_sensor: str | None = options.get(CONF_SOLAR_ENERGY_SENSOR)
        # Today's energy of the solar sensor, and the start of that day
        self._solar_energy: tuple[datetime, float | None] | None = None
        self._solar_energy_failed = False

    @property
    def power(self) -> int | None:
        """Home power, corrected for what the library's value leaves out, in W.

        It always adds "Storage" and "Generation & Battery" clamps. A solar sensor
        from the options only replaces the solar of "Generation" clamps.
        Its value stays in Home Assistant: it is never sent to myenergi.
        """
        home_power: int | None = self._client.consumption_home
        if home_power is None:
            return None
        clamps = self._client.get_power_totals()
        house_power: int = (
            home_power
            + (clamps.get(CT_STORAGE) or 0)
            + (clamps.get(CT_GENERATION_BATTERY) or 0)
        )
        if self._solar_power_sensor is None:
            return house_power
        solar_power = self._read_solar_power(self._solar_power_sensor)
        if solar_power is None:
            return None
        # Home power already holds myenergi's own solar: take that out first
        return round(house_power - (self._client.power_generation or 0) + solar_power)

    @property
    def grid_net_energy(self) -> float | None:
        """Today's import minus export, in kWh."""
        imported: float | None = self._client.energy_imported
        exported: float | None = self._client.energy_exported
        if imported is None or exported is None:
            return None
        return imported - exported

    @property
    def has_home_energy_balance(self) -> bool:
        """Whether the cloud totals hold everything that Home energy needs.

        Home power leaves out "Storage" and "Generation & Battery" clamps, so
        Home energy does too.
        """
        return self._totals_hold_all(CT_BATTERY)

    @property
    def has_energy_balance(self) -> bool:
        """Whether the cloud totals hold everything that House energy needs.

        A solar power sensor needs its energy sensor too, or its panels would be
        left out.
        """
        if self._solar_power_sensor and not self._solar_energy_sensor:
            return False
        return self._totals_hold_all(CT_BATTERY, CT_STORAGE, CT_GENERATION_BATTERY)

    @property
    def home_energy(self) -> float | None:
        """Today's Home energy, with the solar that myenergi measures, in kWh."""
        return self._energy_balance(self._client.energy_generated)

    @property
    def energy(self) -> float | None:
        """Today's House energy, with the chosen solar sensor if any, in kWh."""
        if not self._solar_energy_sensor:
            return self.home_energy
        read_for, solar = self._solar_energy or (None, None)
        if read_for != dt_util.as_utc(dt_util.start_of_local_day()):
            return None
        return self._energy_balance(solar)

    def _totals_hold_all(self, *clamp_types: str) -> bool:
        """Whether the cloud totals miss nothing: no Libbi and no such clamps.

        They have no energy for battery clamps, and a balance with a Libbi is
        not tested.
        """
        devices = self._client.get_devices_sync()
        if any(device.kind == LIBBI for device in devices):
            return False
        # Also the clamps of a device that dropped out, or the method would switch
        return not any(
            clamp.name in clamp_types for device in devices for clamp in device.clamps
        )

    def _energy_balance(self, solar: float | None) -> float | None:
        """Return import - export + solar - Zappi - Eddi of today, in kWh."""
        start_of_day = dt_util.as_utc(dt_util.start_of_local_day())
        energy = self.grid_net_energy
        if energy is None or solar is None:
            return None
        energy += solar
        for device in self._client.get_devices_sync():
            if not isinstance(device, MeteredDevice) or device.kind == LIBBI:
                continue
            if device.history_start != start_of_day:
                # A device that is gone used nothing that can still be read
                if device.is_gone:
                    continue
                return None
            if device.energy_total is None:
                return None
            energy -= device.energy_total
        return energy

    async def async_read_solar_energy(self, start_of_day: datetime) -> None:
        """Read today's energy of the chosen solar sensor, if there is one."""
        if self._solar_energy_sensor:
            energy = await self._async_solar_statistics(
                self._solar_energy_sensor, start_of_day
            )
            self._solar_energy = (start_of_day, energy)

    async def _async_solar_statistics(
        self, entity_id: str, start_of_day: datetime
    ) -> float | None:
        """Today's change of the solar energy sensor in kWh, from its statistics."""
        if "recorder" not in self._hass.config.components:
            return None
        try:
            statistics = await get_instance(self._hass).async_add_executor_job(
                statistic_during_period,
                self._hass,
                start_of_day,
                None,
                entity_id,
                {"change"},
                {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            )
        except Exception as exception:
            # Everything: a solar sensor is extra, and may not take the devices down
            if not self._solar_energy_failed:
                _LOGGER.warning(
                    "Could not read the statistics of %s: %s", entity_id, exception
                )
            self._solar_energy_failed = True
            return None
        self._solar_energy_failed = False
        change = statistics.get("change")
        # No statistics yet today, unless the sensor itself is gone
        if change is None and self._hass.states.get(entity_id):
            return 0.0
        return change

    def _read_solar_power(self, entity_id: str) -> float | None:
        """Read the solar sensor in W, None when it has no usable value."""
        state = self._hass.states.get(entity_id)
        if state is None:
            return None
        try:
            power = float(state.state)
        except ValueError:
            # Many inverters switch off when there is no solar power
            return None if self._is_full_daylight() else 0
        if not math.isfinite(power):
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit not in PowerConverter.VALID_UNITS:
            return None
        return PowerConverter.convert(power, unit, UnitOfPower.WATT)

    def _is_full_daylight(self) -> bool:
        """Whether an inverter should be running: not close to sunrise or sunset."""
        now = dt_util.utcnow()
        return sun.is_up(self._hass, now - INVERTER_START_TIME) and sun.is_up(
            self._hass, now + INVERTER_START_TIME
        )
