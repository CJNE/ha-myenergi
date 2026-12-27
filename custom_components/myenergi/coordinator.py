"""Data update coordinators for myenergi."""

import logging
from dataclasses import dataclass
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import override

import homeassistant.util.dt as dt_util
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed
from pymyenergi import EDDI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.client import MyenergiClient
from pymyenergi.connection import Connection
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials
from pymyenergi.tariff import Price
from pymyenergi.tariff import prices_from_intervals
from pymyenergi.tariff import prices_from_schedules

from .const import CONF_FAST_HISTORY
from .const import CONF_HISTORY_INTERVAL
from .const import CONF_SCAN_INTERVAL
from .const import DOMAIN
from .const import REAUTH_APP_LOGIN
from .history import ChangeHistory
from .house import House
from .tariff import current_price
from .tariff import pick_hub
from .tariff import redact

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

type MyenergiConfigEntry = ConfigEntry[MyenergiRuntimeData]


def _update_failed(key: str, err: MyenergiException) -> UpdateFailed:
    """Return the error of a failed read, with the reason that myenergi gives."""
    return UpdateFailed(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"reason": str(err)},
    )


class MyenergiDataUpdateCoordinator(DataUpdateCoordinator[None]):
    """Class to manage fetching data from the API."""

    config_entry: MyenergiConfigEntry

    def __init__(
        self, hass: HomeAssistant, client: MyenergiClient, entry: MyenergiConfigEntry
    ) -> None:
        """Initialize."""
        self.client = client
        self._cancel_command_refreshes: list = []
        entry.async_on_unload(self._async_cancel_command_refreshes)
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
        self.house = House(hass, client, entry.options)
        # When the latest poll began, so entities can tell if it saw a command
        self.poll_started_at = dt_util.utcnow()
        self.changes = ChangeHistory()
        # What had entities to make at setup; None before the first poll
        self._known_parts: set[tuple[Any, ...]] | None = None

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

    async def _async_refresh_history(
        self, now: datetime, start_of_day: datetime
    ) -> None:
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
            # Everything: the totals are extra, and may not take the live values
            # down. But without any totals yet, fail the update so setup is retried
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
            await self.house.async_read_solar_energy(start_of_day)
        self._history_read_at = now

    @override
    async def _async_update_data(self) -> None:
        """Update data via library."""
        utc_today = dt_util.as_utc(dt_util.start_of_local_day())
        now = self.poll_started_at = dt_util.utcnow()
        try:
            await self.client.refresh()
            # False: the devices as just read, without reading them again
            self.changes.record(await self.client.get_devices("all", False))
            if self._history_is_due(now, utc_today):
                await self._async_refresh_history(now, utc_today)
        except MyenergiException as err:
            # A refused API key needs the user (reauth). A refused app login is
            # also a WrongCredentials, but says nothing about the API key.
            if isinstance(err, WrongCredentials) and not isinstance(
                err, WrongAppCredentials
            ):
                self._async_abort_app_reauth()
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="api_key_refused",
                    translation_placeholders={"reason": str(err)},
                ) from err
            raise _update_failed("update_failed", err) from err
        self._async_reload_for_new_parts()

    @callback
    def _async_reload_for_new_parts(self) -> None:
        """Set the entry up again for a device or clamp that has no entities yet."""
        devices = self.client.get_devices_sync()
        parts: set[tuple[Any, ...]] = {(device.serial_number,) for device in devices}
        parts |= {
            (device.serial_number, number, clamp.name)
            for device in devices
            for number, clamp in enumerate(device.clamps, start=1)
            if clamp.is_assigned
        }
        if self._known_parts is None:
            self._known_parts = parts
        elif new := parts - self._known_parts:
            _LOGGER.debug("Reloading for %s new devices or clamps", len(new))
            # Also when it drops out and returns before the reload is done
            self._known_parts |= new
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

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

    async def _async_refresh_after_delay(self, now: datetime) -> None:
        await self.async_refresh()


class MyenergiTariffDataUpdateCoordinator(DataUpdateCoordinator):
    """Fetch the account's electricity tariff and half-hourly price schedule.

    Kept separate from the device coordinator: these calls go to the account API
    host rather than the director, and the data changes rarely.
    """

    config_entry: MyenergiConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        client: MyenergiClient,
        connection: Connection,
        entry: MyenergiConfigEntry,
    ) -> None:
        """Initialize."""
        self.api = client.hub
        self._connection = connection
        self._hub_serial = client.serial_number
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
        entry.async_on_unload(
            async_track_time_change(
                hass, self._async_start_half_hour, minute=[0, 30], second=5
            )
        )

    @callback
    def _async_start_half_hour(self, _now: datetime) -> None:
        """Show the prices of the new half hour, and read them when they are missing.


        They are after midnight, when the prices of the new day were not out yet at
        the last read. A saved schedule holds every day, so it is not read again.
        Nothing is read while every tariff entity is disabled.
        """
        if next(self.async_contexts(), None) is None:
            return
        self.async_update_listeners()
        has_schedules = bool((self.data or {}).get("schedules"))
        if not has_schedules and current_price(self.prices, dt_util.now()) is None:
            self.config_entry.async_create_task(self.hass, self.async_request_refresh())

    async def async_sign_in(self) -> None:
        """Sign in or renew the app token, and find the account's location.

        A guest account needs its location for every other app request.
        """
        # pycognito is blocking, so it runs off the event loop.
        await self.hass.async_add_executor_job(self._connection.checkAndUpdateToken)
        if not self._location_known:
            await self._connection.discoverLocations()
            self._location_known = True

    @override
    async def _async_update_data(self) -> dict[str, Any]:
        """Read the current supplier, tariff and price schedule."""
        try:
            await self.async_sign_in()
            hubs = await self.api.account_hubs()
            hub = pick_hub(hubs, self._hub_serial)
            if hub is None:
                raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_hubs")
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
        except WrongCredentials as err:
            # Not ConfigEntryAuthFailed: that would ask for the API key
            self.config_entry.async_start_reauth(
                self.hass, data={REAUTH_APP_LOGIN: True}
            )
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="app_login_refused"
            ) from err
        except MyenergiException as err:
            _LOGGER.debug("myenergi tariff refresh failed: %s", err)
            raise _update_failed("tariff_failed", err) from err

    async def _async_half_hour_prices(
        self, hub_id: int | str
    ) -> dict[date, dict[str, Any]]:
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
                # Everything: one day of prices may not take the tariff down
                _LOGGER.debug("myenergi prices for %s failed: %s", day, exception)
                found = []
            if found:
                prices[day] = reply
            elif day in self._prices:
                prices[day] = self._prices[day]
        self._prices = prices
        return prices

    @staticmethod
    def _half_hours(reply: dict[str, Any], day: date) -> list[Price]:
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


@dataclass
class MyenergiRuntimeData:
    """What a loaded entry holds: a reader for the devices and one for the tariff."""

    devices: MyenergiDataUpdateCoordinator
    # None without an app login
    tariff: MyenergiTariffDataUpdateCoordinator | None
