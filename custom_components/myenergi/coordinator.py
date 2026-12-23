"""Data update coordinators for myenergi."""

import logging
from collections.abc import Callable
from datetime import timedelta

import homeassistant.util.dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials

from .command_watch import CommandWatches
from .const import CONF_SCAN_INTERVAL
from .const import DOMAIN
from .tariff import pick_hub
from .tariff import round_trip_matches
from .tariff import safe_hub

# The cloud takes a moment to report the result of a command
COMMAND_POLL_INTERVAL = timedelta(seconds=5)
COMMAND_POLLS = 5
SCAN_INTERVAL = timedelta(seconds=60)
# Polling faster than this only loads the myenergi cloud
MIN_SCAN_INTERVAL = timedelta(seconds=10)
# Tariffs change rarely, so this is polled far more slowly than the devices.
TARIFF_SCAN_INTERVAL = timedelta(minutes=60)

_LOGGER: logging.Logger = logging.getLogger(__package__)

type MyenergiConfigEntry = ConfigEntry[MyenergiDataUpdateCoordinator]


class MyenergiDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    def __init__(self, hass: HomeAssistant, client: MyenergiClient, entry) -> None:
        """Initialize."""
        self.client = client
        self.command_watches = CommandWatches(self, entry)
        self._cancel_command_refreshes: list = []
        self._command_polls_left = 0
        # Per setting: tells whether the polled data shows the requested value
        self._unconfirmed: dict[object, Callable[[], bool]] = {}
        entry.async_on_unload(self._async_cancel_command_refreshes)
        # Set during setup when the entry has an app login
        self.tariff: MyenergiTariffDataUpdateCoordinator | None = None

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

    async def _async_update_data(self):
        """Update data via library."""
        today = dt_util.now()
        today = today.replace(hour=0, minute=0, second=0, microsecond=0)
        utc_today = dt_util.as_utc(today)
        _LOGGER.debug(
            f"Refresh history local start of day in UTC {utc_today} {utc_today.tzinfo}"
        )
        try:
            await self.hass.async_add_executor_job(
                self.client._connection.checkAndUpdateToken
            )
            await self.client.refresh()
            await self.client.refresh_history(utc_today, 24, "hour")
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
                raise ConfigEntryAuthFailed(
                    f"myenergi refused the API key: {reason}"
                ) from exception
            raise UpdateFailed(f"myenergi update failed: {reason}") from exception

    @callback
    def async_refresh_after_command(
        self, key: object, confirmed: Callable[[], bool]
    ) -> None:
        """Poll every few seconds until the data shows what a command did."""
        self._async_cancel_command_refreshes()
        self._unconfirmed[key] = confirmed
        self._command_polls_left = COMMAND_POLLS
        self._cancel_command_refreshes = [
            async_call_later(
                self.hass, COMMAND_POLL_INTERVAL * n, self._async_refresh_after_delay
            )
            for n in range(1, COMMAND_POLLS + 1)
        ]

    @callback
    def _async_cancel_command_refreshes(self) -> None:
        for cancel in self._cancel_command_refreshes:
            cancel()
        self._cancel_command_refreshes = []

    async def _async_refresh_after_delay(self, now) -> None:
        self._command_polls_left -= 1
        # A command sent during this poll may not be in its data yet
        sent_before = list(self._unconfirmed.items())
        await self.async_refresh()
        # After a failed poll the library still holds the value it sent
        if self.last_update_success:
            for key, confirmed in sent_before:
                if self._unconfirmed.get(key) is confirmed and confirmed():
                    del self._unconfirmed[key]
        if not self._unconfirmed or not self._command_polls_left:
            self._async_cancel_command_refreshes()
            self._unconfirmed.clear()


class MyenergiTariffDataUpdateCoordinator(DataUpdateCoordinator):
    """Fetch the account's electricity tariff and half-hourly price schedule.

    Kept separate from the device coordinator: these calls go to the account API
    host rather than the director, and the data changes rarely.
    """

    def __init__(self, hass: HomeAssistant, api, connection, hub_serial, entry) -> None:
        """Initialize."""
        self.api = api
        self._connection = connection
        self._hub_serial = hub_serial
        # Half-hour prices last read, per day, and the tariff they belong to
        self._prices: dict = {}
        self._prices_tariff: tuple | None = None

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_tariff",
            update_interval=TARIFF_SCAN_INTERVAL,
        )

    async def _async_update_data(self):
        """Read the current supplier, tariff and price schedule."""
        try:
            # pycognito is blocking, so refresh the token off the event loop.
            await self.hass.async_add_executor_job(self._connection.checkAndUpdateToken)
            hubs = await self.api.hubs()
            hub = pick_hub(hubs, self._hub_serial)
            if hub is None:
                raise UpdateFailed("The myenergi account returned no hubs")
            # Drops hubPassword before the data goes anywhere else.
            hub = safe_hub(hub)
            provider = await self.api.current_provider(hub["hubId"]) or {}
            schedules = await self.api.price_schedules(hub["hubId"])
            for schedule in schedules:
                if not round_trip_matches(schedule.get("tariffs") or []):
                    _LOGGER.warning(
                        "myenergi tariff: bands for days %s did not survive a "
                        "band/slot round trip, so this schedule should not be "
                        "written back until that is understood",
                        schedule.get("days"),
                    )
            prices = []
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
            return {
                "hub": hub,
                "provider": provider,
                "schedules": schedules,
                "prices": prices,
            }
        except UpdateFailed:
            raise
        except Exception as exception:
            _LOGGER.debug("myenergi tariff refresh failed: %s", exception)
            raise UpdateFailed(
                f"Could not read the myenergi account tariff: {exception}"
            ) from exception

    async def _async_half_hour_prices(self, hub_id) -> list:
        """Today's and tomorrow's prices, for a tariff without a saved schedule.

        Tomorrow is included so the price is there right after midnight. It is
        published in the early afternoon, so it can still be missing. Each day
        is read on its own; a failed or empty read keeps what was read before.
        """
        today = dt_util.now().date()
        prices = {}
        for day in (today, today + timedelta(days=1)):
            try:
                found = await self.api.price_intervals(hub_id, day)
            except Exception as exception:
                _LOGGER.debug("myenergi prices for %s failed: %s", day, exception)
                found = []
            prices[day] = found or self._prices.get(day, [])
        self._prices = prices
        return [interval for day in prices.values() for interval in day]
