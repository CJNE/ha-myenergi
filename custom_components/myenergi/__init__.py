"""
Custom integration to integrate myenergi with Home Assistant.

For more details about this integration, please refer to
https://github.com/cjne/myenergi
"""

import asyncio
import logging
from datetime import timedelta

import homeassistant.util.dt as dt_util
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core_config import Config
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed
from pymyenergi.client import MyenergiClient
from pymyenergi.connection import Connection
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import CONF_PASSWORD
from .const import CONF_SCAN_INTERVAL
from .const import CONF_USERNAME
from .const import DOMAIN
from .const import PLATFORMS
from .const import STARTUP_MESSAGE
from .tariff import MyenergiTariffApi
from .tariff import build_schedules
from .tariff import describe_choices
from .tariff import find_provider_row
from .tariff import missing_days
from .tariff import pick_hub
from .tariff import round_trip_matches
from .tariff import safe_hub
from .tariff import save_succeeded

SCAN_INTERVAL = timedelta(seconds=60)
# Tariffs change rarely, so this is polled far more slowly than the devices.
TARIFF_SCAN_INTERVAL = timedelta(minutes=60)

SERVICE_SET_TARIFF_PRICES = "set_tariff_prices"
SERVICE_SET_ENERGY_TARIFF = "set_energy_tariff"

SET_TARIFF_PRICES_SCHEMA = vol.Schema(
    {vol.Required("schedules"): vol.Any([dict], dict)}
)
SET_ENERGY_TARIFF_SCHEMA = vol.Schema(
    {vol.Required("supplier"): cv.string, vol.Required("tariff"): cv.string}
)

# Set up from the UI only; there is no YAML configuration.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup(hass: HomeAssistant, config: Config):
    """Set up this integration using YAML is not supported."""
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Give entries from before unique ids their hub serial as unique id."""
    if entry.version == 1 and entry.minor_version < 2:
        serial = entry.data[CONF_USERNAME]
        unique_id = entry.unique_id
        # A hub that was added twice keeps only one unique id
        if unique_id is None and not any(
            other.unique_id == serial
            for other in hass.config_entries.async_entries(DOMAIN)
        ):
            unique_id = serial
        hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, minor_version=2
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Set up this integration using UI."""
    if hass.data.get(DOMAIN) is None:
        hass.data.setdefault(DOMAIN, {})
        _LOGGER.info(STARTUP_MESSAGE)

    username = entry.data.get(CONF_USERNAME)
    password = entry.data.get(CONF_PASSWORD)
    app_email = entry.data.get(CONF_APP_EMAIL)
    app_password = entry.data.get(CONF_APP_PASSWORD)

    async_client = get_async_client(hass)

    # The app login and location lookup need the internet. When they fail (for
    # example Home Assistant starts before the internet is back), let Home
    # Assistant retry the setup later instead of giving up (#812).
    try:
        conn = await hass.async_add_executor_job(
            Connection, username, password, app_password, app_email, 20, async_client
        )
        if app_email and app_password:
            await conn.discoverLocations()
    except Exception as exception:
        raise ConfigEntryNotReady(
            f"myenergi app login failed: {type(exception).__name__}"
        ) from exception

    client = MyenergiClient(conn)

    coordinator = MyenergiDataUpdateCoordinator(hass, client=client, entry=entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    # The account tariff lives behind the app (Cognito) login, not the hub
    # serial and API key, so these entities are optional.
    coordinator.tariff = None
    tariff_api = MyenergiTariffApi(conn)
    if tariff_api.available:
        tariff_coordinator = MyenergiTariffDataUpdateCoordinator(
            hass, tariff_api, conn, client.serial_number, entry
        )
        # Deliberately not a first_refresh: failing to read the tariff must not
        # stop the devices from being set up.
        await tariff_coordinator.async_refresh()
        coordinator.tariff = tariff_coordinator
    else:
        _LOGGER.debug(
            "myenergi app credentials are not set, skipping account tariff entities"
        )

    await _async_setup_tariff_services(hass)

    for platform in PLATFORMS:
        if entry.options.get(platform, True):
            coordinator.platforms.append(platform)
            # await hass.config_entries.async_forward_entry_setups(entry, platform)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Reload the entry when its options change (e.g. scan_interval). Register the
    # listener through async_on_unload so the unsub handle is tracked and the
    # listener is removed on unload — otherwise every setup stacks another copy
    # and an options change fires the reload handler multiple times.
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


class MyenergiDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    def __init__(self, hass: HomeAssistant, client: MyenergiClient, entry) -> None:
        """Initialize."""
        self.client = client
        self.platforms = []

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
            return {"hub": hub, "provider": provider, "schedules": schedules}
        except UpdateFailed:
            raise
        except Exception as exception:
            _LOGGER.debug("myenergi tariff refresh failed: %s", exception)
            raise UpdateFailed(
                f"Could not read the myenergi account tariff: {exception}"
            ) from exception


def _tariff_coordinators(hass: HomeAssistant):
    """Every loaded entry that has an account tariff coordinator."""
    return [
        coordinator.tariff
        for coordinator in hass.data.get(DOMAIN, {}).values()
        if getattr(coordinator, "tariff", None) is not None
    ]


async def _async_setup_tariff_services(hass: HomeAssistant) -> None:
    """Register the tariff services once, however many entries there are."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_TARIFF_PRICES):
        return

    def get_coordinator():
        coordinators = _tariff_coordinators(hass)
        if not coordinators:
            raise ServiceValidationError(
                "No myenergi account tariff is available. Add the app login under "
                "Reconfigure in the myenergi integration."
            )
        return coordinators[0]

    async def call_with_token(coordinator, action):
        """Run a call with a fresh token, retrying once if it is rejected.

        pymyenergi does not refresh or retry on a 401 by itself. The first
        token refresh is inside the try as well, because a wrong app password
        is rejected there rather than by the call itself (#811).
        """
        try:
            await hass.async_add_executor_job(
                coordinator.api.connection.checkAndUpdateToken
            )
            return await action()
        except WrongCredentials:
            _LOGGER.debug("myenergi rejected the tariff call, refreshing the token")
            try:
                await hass.async_add_executor_job(
                    coordinator.api.connection.checkAndUpdateToken
                )
                return await action()
            except WrongCredentials as err:
                raise HomeAssistantError(
                    "myenergi rejected the app credentials while changing the "
                    "tariff. Check the app login under Reconfigure in the myenergi "
                    "integration."
                ) from err

    async def location_for_hub(coordinator):
        """The location that owns this hub, needed for its address and setup id."""
        hub = (coordinator.data or {}).get("hub") or {}
        location_id = hub.get("locationId")
        locations = await call_with_token(coordinator, coordinator.api.locations)
        for location in locations:
            if (location.get("address") or {}).get("id") == location_id:
                return location
        if len(locations) == 1:
            return locations[0]
        raise HomeAssistantError(
            "Could not work out which myenergi location this hub belongs to"
        )

    async def energy_setup_id(coordinator):
        """The energySetup id to stamp on a saved schedule."""
        for schedule in (coordinator.data or {}).get("schedules") or []:
            if schedule.get("energySetupId"):
                return schedule["energySetupId"]
        location = await location_for_hub(coordinator)
        setup_id = (location.get("energySetup") or {}).get("id")
        if not setup_id:
            raise HomeAssistantError(
                "This myenergi location has no energy setup, so a price schedule "
                "cannot be saved for it"
            )
        return setup_id

    async def async_set_tariff_prices(call: ServiceCall) -> None:
        """Replace the stored half-hourly price schedule."""
        coordinator = get_coordinator()
        setup_id = await energy_setup_id(coordinator)
        try:
            schedules = build_schedules(call.data["schedules"], setup_id)
        except (TypeError, ValueError) as err:
            # TypeError covers a schedule or band that is not a mapping;
            # ValueError covers the values inside one being wrong. Both are
            # the caller's mistake, so both become ServiceValidationError
            # rather than reaching the user as a raw traceback.
            raise ServiceValidationError(str(err)) from err

        absent = missing_days(schedules)
        if absent:
            _LOGGER.warning(
                "myenergi tariff: this save replaces the whole stored schedule and "
                "leaves days %s with no prices at all",
                absent,
            )

        reply = await call_with_token(
            coordinator, lambda: coordinator.api.save_price_schedules(schedules)
        )
        if not save_succeeded(reply):
            raise HomeAssistantError(
                f"myenergi did not accept the new price schedule: {reply}"
            )
        _LOGGER.info("myenergi tariff: saved %s price schedule(s)", len(schedules))
        await coordinator.async_request_refresh()

    async def async_set_energy_tariff(call: ServiceCall) -> None:
        """Set the supplier and tariff on the account."""
        coordinator = get_coordinator()
        hub = (coordinator.data or {}).get("hub") or {}
        country = hub.get("countryCode") or "GB"
        supplier = call.data["supplier"]
        tariff = call.data["tariff"]

        providers = await call_with_token(
            coordinator, lambda: coordinator.api.providers(country)
        )
        row = find_provider_row(providers, supplier, tariff)
        if row is None:
            raise ServiceValidationError(
                f"myenergi has no tariff '{tariff}' from '{supplier}'. "
                f"Known {describe_choices(providers, supplier)}"
            )

        location = await location_for_hub(coordinator)
        reply = await call_with_token(
            coordinator, lambda: coordinator.api.set_tariff(location, row)
        )
        if not save_succeeded(reply):
            raise HomeAssistantError(f"myenergi did not accept the new tariff: {reply}")
        _LOGGER.info(
            "myenergi tariff: set supplier to %s and tariff to %s",
            row.get("energyProvider"),
            row.get("tariffName"),
        )
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TARIFF_PRICES,
        async_set_tariff_prices,
        schema=SET_TARIFF_PRICES_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_ENERGY_TARIFF,
        async_set_energy_tariff,
        schema=SET_ENERGY_TARIFF_SCHEMA,
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Handle removal of an entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    unloaded = all(
        await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(entry, platform)
                for platform in PLATFORMS
                if platform in coordinator.platforms
            ]
        )
    )
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            for service in (SERVICE_SET_TARIFF_PRICES, SERVICE_SET_ENERGY_TARIFF):
                if hass.services.has_service(DOMAIN, service):
                    hass.services.async_remove(DOMAIN, service)

    return unloaded


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry.

    Delegate to the config-entries manager rather than calling unload+setup
    directly. The manager serialises the unload/setup cycle and rebuilds the
    coordinator (and its refresh scheduler) cleanly; the previous hand-rolled
    approach could race on an options update and leave the entry loaded with a
    coordinator whose polling loop never restarted, stranding all entities as
    unavailable until a full Home Assistant restart.
    """
    await hass.config_entries.async_reload(entry.entry_id)
