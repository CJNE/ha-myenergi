"""
Custom integration to integrate myenergi with Home Assistant.

For more details about this integration, please refer to
https://github.com/cjne/myenergi
"""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.typing import ConfigType
from pymyenergi.client import MyenergiClient
from pymyenergi.connection import Connection

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import CONF_PASSWORD
from .const import CONF_SCAN_INTERVAL
from .const import CONF_USERNAME
from .const import DOMAIN
from .const import PLATFORMS
from .coordinator import MAX_SCAN_INTERVAL
from .coordinator import MIN_SCAN_INTERVAL
from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .coordinator import MyenergiRuntimeData
from .coordinator import MyenergiTariffDataUpdateCoordinator
from .entity import hub_device_info
from .services import async_setup_services

# Set up from the UI only; there is no YAML configuration.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_LOGGER: logging.Logger = logging.getLogger(__package__)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions. Setting up with YAML is not supported."""
    async_setup_services(hass)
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
    if entry.version == 1 and entry.minor_version < 4:
        # The update interval used to have other limits, or none
        data, options = dict(entry.data), dict(entry.options)
        for settings in (data, options):
            if CONF_SCAN_INTERVAL in settings:
                seconds = settings[CONF_SCAN_INTERVAL]
                seconds = max(seconds, MIN_SCAN_INTERVAL.total_seconds())
                seconds = min(seconds, MAX_SCAN_INTERVAL.total_seconds())
                settings[CONF_SCAN_INTERVAL] = seconds
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=4
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MyenergiConfigEntry) -> bool:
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
    # No entity shows the export margin, and reading it can hold up every device
    client = MyenergiClient(conn, read_export_margin=False)
    coordinator = MyenergiDataUpdateCoordinator(hass, client=client, entry=entry)

    # The account tariff lives behind the app (Cognito) login, not the hub
    # serial and API key, so these entities are optional.
    tariff = None
    if app_email and app_password:
        tariff = MyenergiTariffDataUpdateCoordinator(hass, client, conn, entry)
        # Deliberately not a first_refresh: failing to read the tariff must not
        # stop the devices from being set up. It comes before the devices, as it
        # looks up the location a guest account needs for every app request.
        await tariff.async_refresh()
    else:
        _LOGGER.debug(
            "myenergi app credentials are not set, skipping account tariff entities"
        )

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = MyenergiRuntimeData(devices=coordinator, tariff=tariff)

    # The other devices are linked to the hub, so it has to be there first
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_info(client)
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _remove_clamps_devices(hass, entry)

    return True


def _remove_clamps_devices(hass: HomeAssistant, entry: MyenergiConfigEntry) -> None:
    """Move what is on a "Zappi clamps" device to the Zappi, and remove it.

    Up to 0.4.0 the totals of external clamps had a device of their own. The
    platforms move the sensors they still create; this moves the other ones.
    """
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    devices = {
        str(identifier): device
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        for _, identifier in device.identifiers
    }
    for identifier, clamps in devices.items():
        device = devices.get(identifier.removesuffix("-clamps"))
        # Removing a device deletes its entities, so not without a place to go
        if device is None or device is clamps:
            continue
        for entity in er.async_entries_for_device(
            entity_registry, clamps.id, include_disabled_entities=True
        ):
            entity_registry.async_update_entity(entity.entity_id, device_id=device.id)
        device_registry.async_remove_device(clamps.id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: MyenergiConfigEntry, device: DeviceEntry
) -> bool:
    """Let the user delete a device that is no longer in use.

    That is the tariff device once the app login is removed, and a device that the
    cloud no longer reports. A refusal is raised, so that the user reads why.
    """
    if (DOMAIN, f"{entry.entry_id}-account") in device.identifiers:
        if entry.data.get(CONF_APP_EMAIL):
            raise _refuse_delete("tariff_in_use")
        return True
    # Without a loaded entry it is not known which devices are still there
    if entry.state is not ConfigEntryState.LOADED:
        raise _refuse_delete("delete_not_loaded")
    if _is_in_use(entry.runtime_data.devices.client, device):
        raise _refuse_delete("device_in_use")
    return True


def _refuse_delete(key: str) -> HomeAssistantError:
    """Return the error that Home Assistant shows instead of deleting a device."""
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def _is_in_use(client: MyenergiClient, device: DeviceEntry) -> bool:
    """Whether this is the hub, or belongs to a device the cloud still reports."""
    reported = {
        str(found.serial_number)
        for found in client.get_devices_sync()
        if not found.is_gone
    }
    return any(
        identifier == client.serial_number or str(identifier) in reported
        for _, identifier in device.identifiers
    )


async def async_unload_entry(hass: HomeAssistant, entry: MyenergiConfigEntry) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
