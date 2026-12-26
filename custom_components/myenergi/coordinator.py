"""Data update coordinators for myenergi."""

import logging
import math
from datetime import date
from datetime import datetime
from datetime import timedelta

import homeassistant.util.dt as dt_util
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistic_during_period
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.const import UnitOfEnergy
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import sun
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util.unit_conversion import PowerConverter
from pymyenergi import EDDI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.base_device import MeteredDevice
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials
from pymyenergi.hub import Hub
from pymyenergi.tariff import Price
from pymyenergi.tariff import prices_from_intervals
from pymyenergi.tariff import prices_from_schedules

from .const import CONF_FAST_HISTORY
from .const import CONF_HISTORY_INTERVAL
from .const import CONF_SCAN_INTERVAL
from .const import CONF_SOLAR_ENERGY_SENSOR
from .const import CONF_SOLAR_POWER_SENSOR
from .const import DOMAIN
from .const import REAUTH_APP_LOGIN
from .history import ChangeHistory
from .tariff import pick_hub
from .tariff import redact

# Clamp types that the library does not count in home power. The myenergi app does.
CT_STORAGE = "Storage"
# The AC cable of a hybrid inverter: solar and battery together
CT_GENERATION_BATTERY = "Generation & Battery"

# Around sunrise and sunset an inverter may be off while the sun is up
INVERTER_START_TIME = timedelta(hours=1)

# The cloud takes a moment to report the result of a command
REFRESH_AFTER_COMMAND = (
    timedelta(seconds=5),
    timedelta(seconds=10),
    timedelta(seconds=15),
)
SCAN_INTERVAL = timedelta(seconds=60)
# Polling faster than this only loads the myenergi cloud
MIN_SCAN_INTERVAL = timedelta(seconds=10)
MAX_SCAN_INTERVAL = timedelta(minutes=5)
# Tariffs change rarely, so this is polled far more slowly than the devices.
TARIFF_SCAN_INTERVAL = timedelta(minutes=60)
# Today's energy totals change slowly and are a full day of data per device
HISTORY_INTERVAL = timedelta(minutes=5)
MIN_HISTORY_INTERVAL = timedelta(minutes=1)
MAX_HISTORY_INTERVAL = timedelta(minutes=15)
# While a device charges, heats or discharges, the totals change fast
BUSY_HISTORY_INTERVAL = timedelta(minutes=1)
# More than this on a device's own clamps is charging or heating, not standby
BUSY_POWER = 100
# Home Assistant may run a poll up to a second early; it must still count
POLL_TOLERANCE = timedelta(seconds=5)

_LOGGER: logging.Logger = logging.getLogger(__package__)

type MyenergiConfigEntry = ConfigEntry[MyenergiDataUpdateCoordinator]


class MyenergiDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    config_entry: MyenergiConfigEntry

    def __init__(self, hass: HomeAssistant, client: MyenergiClient, entry) -> None:
        """Initialize."""
        self.client = client
        self._cancel_command_refreshes: list = []
        entry.async_on_unload(self._async_cancel_command_refreshes)
        # Set during setup when the entry has an app login
        self.tariff: MyenergiTariffDataUpdateCoordinator | None = None
        # The day that the energy totals are for
        self.history_start: datetime | None = None
        self._history_read_at: datetime | None = None
        self._history_failed = False
        self._history_interval = timedelta(
            minutes=entry.options.get(
                CONF_HISTORY_INTERVAL, HISTORY_INTERVAL.total_seconds() / 60
            )
        )
        self._fast_history = entry.options.get(CONF_FAST_HISTORY, True)
        # Today's energy of the solar sensor, and the start of that day
        self._solar_energy: tuple[datetime, float | None] | None = None
        self._solar_energy_failed = False
        # When the latest poll began, so entities can tell if it saw a command
        self.poll_started_at = dt_util.utcnow()
        self.changes = ChangeHistory()

        scan_interval = timedelta(
            seconds=entry.options.get(
                CONF_SCAN_INTERVAL,
                entry.data.get(CONF_SCAN_INTERVAL, SCAN_INTERVAL.total_seconds()),
            )
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=scan_interval,
        )

    @property
    def house_power(self) -> int | None:
        """Home power, corrected for what the library's value leaves out.

        It always adds "Storage" and "Generation & Battery" clamps. A solar sensor
        from the options only replaces the solar of "Generation" clamps.
        Its value stays in Home Assistant: it is never sent to myenergi.
        """
        home_power = self.client.consumption_home
        if home_power is None:
            return None
        clamps = self.client.get_power_totals()
        house_power = (
            home_power
            + (clamps.get(CT_STORAGE) or 0)
            + (clamps.get(CT_GENERATION_BATTERY) or 0)
        )
        solar_sensor = self.config_entry.options.get(CONF_SOLAR_POWER_SENSOR)
        if solar_sensor is None:
            return house_power
        solar_power = self._read_solar_power(solar_sensor)
        if solar_power is None:
            return None
        # Home power already holds myenergi's own solar: take that out first
        return round(house_power - (self.client.power_generation or 0) + solar_power)

    def _totals_hold_all(self, *clamp_types: str) -> bool:
        """Whether the cloud totals miss nothing: no Libbi and no such clamps.

        They have no energy for battery clamps, and a balance with a Libbi is
        not tested.
        """
        devices = self.client.get_devices_sync()
        if any(device.kind == LIBBI for device in devices):
            return False
        # Also the clamps of a device that dropped out, or the method would switch
        return not any(
            clamp.name in clamp_types for device in devices for clamp in device.clamps
        )

    @property
    def has_home_energy_balance(self) -> bool:
        """Whether the cloud totals hold everything that Home energy needs.

        Home power leaves out "Storage" and "Generation & Battery" clamps, so
        Home energy does too.
        """
        return self._totals_hold_all("AC Battery")

    @property
    def has_house_energy_balance(self) -> bool:
        """Whether the cloud totals hold everything that House energy needs.

        A solar power sensor needs its energy sensor too, or its panels would be
        left out.
        """
        options = self.config_entry.options
        return self._totals_hold_all(
            "AC Battery", "Storage", "Generation & Battery"
        ) and bool(
            options.get(CONF_SOLAR_ENERGY_SENSOR)
            or not options.get(CONF_SOLAR_POWER_SENSOR)
        )

    @property
    def home_energy(self) -> float | None:
        """Today's Home energy, with the solar that myenergi measures, in kWh."""
        return self._energy_balance(self.client.energy_generated)

    @property
    def house_energy(self) -> float | None:
        """Today's House energy, with the chosen solar sensor if any, in kWh."""
        if not self.config_entry.options.get(CONF_SOLAR_ENERGY_SENSOR):
            return self.home_energy
        read_for, solar = self._solar_energy or (None, None)
        if read_for != dt_util.as_utc(dt_util.start_of_local_day()):
            return None
        return self._energy_balance(solar)

    def _energy_balance(self, solar: float | None) -> float | None:
        """Return import - export + solar - Zappi - Eddi of today, in kWh."""
        start_of_day = dt_util.as_utc(dt_util.start_of_local_day())
        imported = self.client.energy_imported
        exported = self.client.energy_exported
        if imported is None or exported is None or solar is None:
            return None
        house = imported - exported + solar
        for device in self.client.get_devices_sync():
            if not isinstance(device, MeteredDevice) or device.kind == LIBBI:
                continue
            if device.history_start != start_of_day:
                # A device that is gone used nothing that can still be read
                if device.is_gone:
                    continue
                return None
            if device.energy_total is None:
                return None
            house -= device.energy_total
        return house

    async def _read_solar_energy(
        self, entity_id: str, start_of_day: datetime
    ) -> float | None:
        """Today's change of the solar energy sensor in kWh, from its statistics."""
        if "recorder" not in self.hass.config.components:
            return None
        try:
            statistics = await get_instance(self.hass).async_add_executor_job(
                statistic_during_period,
                self.hass,
                start_of_day,
                None,
                entity_id,
                {"change"},
                {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            )
        except Exception as exception:
            if not self._solar_energy_failed:
                _LOGGER.warning(
                    "Could not read the statistics of %s: %s", entity_id, exception
                )
            self._solar_energy_failed = True
            return None
        self._solar_energy_failed = False
        change = statistics.get("change")
        # No statistics yet today, unless the sensor itself is gone
        if change is None and self.hass.states.get(entity_id):
            return 0.0
        return change

    def _read_solar_power(self, entity_id: str) -> float | None:
        """Read the solar sensor in W, None when it has no usable value."""
        state = self.hass.states.get(entity_id)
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
        return sun.is_up(self.hass, now - INVERTER_START_TIME) and sun.is_up(
            self.hass, now + INVERTER_START_TIME
        )

    def _is_busy(self) -> bool:
        """Whether a Zappi, Eddi or Libbi is using or giving energy."""
        return any(
            abs(device.ct_groups.get("ct_internal_load") or 0) > BUSY_POWER
            for device in self.client.get_devices_sync()
            if device.kind in (ZAPPI, EDDI, LIBBI) and not device.is_gone
        )

    def _history_is_due(self, now: datetime, start_of_day: datetime) -> bool:
        """Whether today's energy history needs to be read on this poll."""
        if self._history_read_at is None or self._history_read_at < start_of_day:
            return True
        # Read on every poll just before midnight, so little of the day is lost.
        # Not after a failed read: that one waits the normal interval.
        # A day has 23 or 25 hours when the clock changes, so count in local time.
        tomorrow = dt_util.as_local(start_of_day) + timedelta(days=1)
        end_of_day = dt_util.start_of_local_day(tomorrow)
        interval = self._history_interval
        # A failed read waits the chosen interval, also while busy
        if not self._history_failed:
            if now >= dt_util.as_utc(end_of_day) - HISTORY_INTERVAL:
                return True
            if self._fast_history and self._is_busy():
                interval = BUSY_HISTORY_INTERVAL
        return now - self._history_read_at >= interval - POLL_TOLERANCE

    async def _async_refresh_history(self, now: datetime, start_of_day: datetime):
        """Read today's energy totals. A failure keeps the totals read before."""
        _LOGGER.debug("Refresh history, start of day in UTC %s", start_of_day)
        # When the clock goes back, the day has a 25th hour
        hours = 25 if now - start_of_day >= timedelta(hours=24) else 24
        # Also before a read that fails: the client then drops yesterday's totals
        self.history_start = start_of_day
        try:
            await self.client.refresh_history(start_of_day, hours, "hour")
        except WrongCredentials:
            raise
        except Exception as exception:
            # Without any totals yet, fail the update so setup is retried
            if self._history_read_at is None:
                raise
            if not self._history_failed:
                _LOGGER.warning(
                    "Could not read today's energy totals, keeping the last ones: %s",
                    str(exception) or type(exception).__name__,
                )
            self._history_failed = True
        else:
            self._history_failed = False
            # Read with the cloud totals, so that both are from the same moment
            if entity_id := self.config_entry.options.get(CONF_SOLAR_ENERGY_SENSOR):
                self._solar_energy = (
                    start_of_day,
                    await self._read_solar_energy(entity_id, start_of_day),
                )
        self._history_read_at = now

    async def _async_update_data(self):
        """Update data via library."""
        utc_today = dt_util.as_utc(dt_util.start_of_local_day())
        now = self.poll_started_at = dt_util.utcnow()
        try:
            await self.client.refresh()
            # False: the devices as just read, without reading them again
            self.changes.record(await self.client.get_devices("all", False))
            if self._history_is_due(now, utc_today):
                await self._async_refresh_history(now, utc_today)
        except Exception as exception:
            # Name the cause (timeout, HTTP error, auth failure) in the HA log.
            # pymyenergi raises its exceptions without a message, so fall back
            # to their HTTP status text or the exception's type name.
            reason = (
                str(exception)
                or getattr(exception, "message", "")
                or type(exception).__name__
            )
            # A refused API key needs the user (reauth). A refused app login is
            # also a WrongCredentials, but says nothing about the API key.
            if isinstance(exception, WrongCredentials) and not isinstance(
                exception, WrongAppCredentials
            ):
                self._async_abort_app_reauth()
                raise ConfigEntryAuthFailed(
                    f"myenergi refused the API key: {reason}"
                ) from exception
            raise UpdateFailed(f"myenergi update failed: {reason}") from exception

    @callback
    def _async_abort_app_reauth(self) -> None:
        """Make room for the API key question.

        Home Assistant asks for one login at a time, and the devices need the
        API key. The app password is asked for again at a later tariff poll.
        """
        for flow in self.config_entry.async_get_active_flows(
            self.hass, {SOURCE_REAUTH}
        ):
            if flow.get("step_id") == "reauth_app":
                self.hass.config_entries.flow.async_abort(flow["flow_id"])

    @callback
    def async_refresh_after_command(self) -> None:
        """Poll a few seconds from now, to show what a command did."""
        self._async_cancel_command_refreshes()
        self._cancel_command_refreshes = [
            async_call_later(self.hass, delay, self._async_refresh_after_delay)
            for delay in REFRESH_AFTER_COMMAND
        ]

    @callback
    def _async_cancel_command_refreshes(self) -> None:
        for cancel in self._cancel_command_refreshes:
            cancel()
        self._cancel_command_refreshes = []

    async def _async_refresh_after_delay(self, now) -> None:
        await self.async_refresh()


class MyenergiTariffDataUpdateCoordinator(DataUpdateCoordinator):
    """Fetch the account's electricity tariff and half-hourly price schedule.

    Kept separate from the device coordinator: these calls go to the account API
    host rather than the director, and the data changes rarely.
    """

    config_entry: MyenergiConfigEntry

    def __init__(self, hass: HomeAssistant, connection, hub_serial, entry) -> None:
        """Initialize."""
        self.api = Hub(connection)
        self._connection = connection
        self._hub_serial = hub_serial
        self._location_known = False
        # Half-hour price replies last read, per day, and the tariff they belong to
        self._prices: dict = {}
        self._prices_tariff: tuple | None = None

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_tariff",
            update_interval=TARIFF_SCAN_INTERVAL,
        )

    async def async_sign_in(self) -> None:
        """Sign in or renew the app token, and find the account's location.

        A guest account needs its location for every other app request.
        """
        # pycognito is blocking, so it runs off the event loop.
        await self.hass.async_add_executor_job(self._connection.checkAndUpdateToken)
        if not self._location_known:
            await self._connection.discoverLocations()
            self._location_known = True

    async def _async_update_data(self):
        """Read the current supplier, tariff and price schedule."""
        try:
            await self.async_sign_in()
            hubs = await self.api.account_hubs()
            hub = pick_hub(hubs, self._hub_serial)
            if hub is None:
                raise UpdateFailed("The myenergi account returned no hubs")
            provider = await self.api.current_provider(hub["hubId"]) or {}
            schedules = await self.api.price_schedules(hub["hubId"])
            prices = {}
            if not schedules:
                tariff = (
                    hub["hubId"],
                    provider.get("energyProvider"),
                    provider.get("tariffName"),
                )
                # Never show the previous tariff's prices for a new one
                if tariff != self._prices_tariff:
                    self._prices = {}
                    self._prices_tariff = tariff
                prices = await self._async_half_hour_prices(hub["hubId"])
            data = {
                "hub_id": hub["hubId"],
                "provider": provider,
                "schedules": schedules,
                "prices": prices,
            }
            _LOGGER.debug("myenergi tariff read: %s", redact(data))
            return data
        except UpdateFailed:
            raise
        except WrongCredentials as exception:
            # Not ConfigEntryAuthFailed: that would ask for the API key
            self.config_entry.async_start_reauth(
                self.hass, data={REAUTH_APP_LOGIN: True}
            )
            raise UpdateFailed("myenergi refused the app login") from exception
        except Exception as exception:
            _LOGGER.debug("myenergi tariff refresh failed: %s", exception)
            raise UpdateFailed(
                f"Could not read the myenergi account tariff: {exception}"
            ) from exception

    async def _async_half_hour_prices(self, hub_id) -> dict:
        """Today's and tomorrow's prices, for a tariff without a saved schedule.

        Tomorrow is included so the price is there right after midnight. It is
        published in the early afternoon, so it can still be missing. Each day
        is read on its own; a failed or empty read keeps what was read before.
        """
        today = dt_util.now().date()
        prices = {}
        for day in (today, today + timedelta(days=1)):
            try:
                reply = await self.api.price_intervals(hub_id, day)
                found = self._half_hours(reply, day)
            except Exception as exception:
                _LOGGER.debug("myenergi prices for %s failed: %s", day, exception)
                found = []
            if found:
                prices[day] = reply
            elif day in self._prices:
                prices[day] = self._prices[day]
        self._prices = prices
        return prices

    @staticmethod
    def _half_hours(reply, day: date) -> list[Price]:
        """The half hours of a price reply, in the time of this Home Assistant."""
        return prices_from_intervals(reply, day, dt_util.get_default_time_zone())

    def prices(self, day: date) -> list[Price]:
        """The half-hour prices of a day, from what was read last."""
        data = self.data or {}
        if schedules := data.get("schedules"):
            zone = dt_util.get_default_time_zone()
            return prices_from_schedules(schedules, day, zone)
        return self._half_hours(data.get("prices", {}).get(day), day)

    async def async_prices(self, day: date) -> list[Price]:
        """The half-hour prices of any day, asking myenergi when needed."""
        if prices := self.prices(day):
            return prices
        if self.data.get("schedules"):
            return []
        await self.async_sign_in()
        reply = await self.api.price_intervals(self.data["hub_id"], day)
        return self._half_hours(reply, day)
