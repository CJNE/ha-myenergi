"""
Custom integration to integrate myenergi with Home Assistant.

For more details about this integration, please refer to
https://github.com/cjne/myenergi
"""

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core_config import Config
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.httpx_client import get_async_client
from pymyenergi.client import MyenergiClient
from pymyenergi.connection import Connection
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import WrongCredentials

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import CONF_PASSWORD
from .const import CONF_SCAN_INTERVAL
from .const import CONF_USERNAME
from .const import DOMAIN
from .const import PLATFORMS
from .const import STARTUP_MESSAGE
from .coordinator import MIN_SCAN_INTERVAL
from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .coordinator import MyenergiTariffDataUpdateCoordinator
from .tariff import TariffApiError
from .tariff import build_schedules
from .tariff import describe_choices
from .tariff import find_provider_row
from .tariff import location_update
from .tariff import missing_days
from .tariff import redact
from .tariff import save_succeeded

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
    _LOGGER.info(STARTUP_MESSAGE)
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
    if entry.version == 1 and entry.minor_version < 3:
        # The update interval used to go down to 1 second
        data, options = dict(entry.data), dict(entry.options)
        for settings in (data, options):
            if CONF_SCAN_INTERVAL in settings:
                settings[CONF_SCAN_INTERVAL] = max(
                    settings[CONF_SCAN_INTERVAL], MIN_SCAN_INTERVAL.total_seconds()
                )
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=3
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MyenergiConfigEntry):
    """Set up this integration using UI."""
    username = entry.data.get(CONF_USERNAME)
    password = entry.data.get(CONF_PASSWORD)
    app_email = entry.data.get(CONF_APP_EMAIL)
    app_password = entry.data.get(CONF_APP_PASSWORD)

    # With a lazy app login, creating the connection does not go online, so a
    # failing app login cannot stop the devices.
    conn = Connection(
        username,
        password,
        app_password,
        app_email,
        20,
        get_async_client(hass),
        lazy_app_login=True,
    )
    client = MyenergiClient(conn)
    coordinator = MyenergiDataUpdateCoordinator(hass, client=client, entry=entry)

    # The account tariff lives behind the app (Cognito) login, not the hub
    # serial and API key, so these entities are optional.
    if app_email and app_password:
        coordinator.tariff = MyenergiTariffDataUpdateCoordinator(
            hass, conn, client.serial_number, entry
        )
        # Deliberately not a first_refresh: failing to read the tariff must not
        # stop the devices from being set up. It comes before the devices, as it
        # looks up the location a guest account needs for every app request.
        await coordinator.tariff.async_refresh()
    else:
        _LOGGER.debug(
            "myenergi app credentials are not set, skipping account tariff entities"
        )

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    await _async_setup_tariff_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Reload the entry when its options change (e.g. scan_interval). Register the
    # listener through async_on_unload so the unsub handle is tracked and the
    # listener is removed on unload — otherwise every setup stacks another copy
    # and an options change fires the reload handler multiple times.
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


def _loaded_entries(hass: HomeAssistant) -> list[MyenergiConfigEntry]:
    """Every myenergi entry that is set up."""
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def _tariff_coordinators(hass: HomeAssistant):
    """Every loaded entry that has an account tariff coordinator."""
    return [
        entry.runtime_data.tariff
        for entry in _loaded_entries(hass)
        if entry.runtime_data.tariff is not None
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
        sign in is inside the try as well, because a wrong app password
        is rejected there rather than by the call itself (#811).
        """
        try:
            try:
                await coordinator.async_sign_in()
                return await action()
            except WrongCredentials:
                _LOGGER.debug("myenergi rejected the tariff call, refreshing the token")
                await coordinator.async_sign_in()
                return await action()
        except WrongCredentials as err:
            raise HomeAssistantError(
                "myenergi rejected the app credentials while changing the "
                "tariff. Check the app login under Reconfigure in the myenergi "
                "integration."
            ) from err
        except MyenergiException as err:
            raise HomeAssistantError(f"Could not reach myenergi: {err}") from err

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

        _LOGGER.debug("myenergi tariff: saving schedules %s", schedules)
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
            coordinator, lambda: coordinator.api.energy_providers(country)
        )
        row = find_provider_row(providers, supplier, tariff)
        if row is None:
            raise ServiceValidationError(
                f"myenergi has no tariff '{tariff}' from '{supplier}'. "
                f"Known {describe_choices(providers, supplier)}"
            )

        location = await location_for_hub(coordinator)
        try:
            address, energy_setup = location_update(location, row)
        except TariffApiError as err:
            raise HomeAssistantError(str(err)) from err
        _LOGGER.debug(
            "myenergi tariff: saving %s",
            redact({"address": address, "energySetup": energy_setup}),
        )
        reply = await call_with_token(
            coordinator,
            lambda: coordinator.api.save_location(address, energy_setup),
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


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: MyenergiConfigEntry, device: DeviceEntry
) -> bool:
    """Let the user delete the account device once the app login is removed."""
    account = (DOMAIN, f"{entry.entry_id}-account")
    return account in device.identifiers and not entry.data.get(CONF_APP_EMAIL)


async def async_unload_entry(hass: HomeAssistant, entry: MyenergiConfigEntry) -> bool:
    """Handle removal of an entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # Older Home Assistant still counts this entry as loaded here
        others = [e for e in _loaded_entries(hass) if e.entry_id != entry.entry_id]
        if not others:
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
