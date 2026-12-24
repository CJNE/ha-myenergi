"""Actions (services) of the myenergi integration.

They are registered at startup, so automations can be checked even while no
entry is loaded.
"""

import logging

import voluptuous as vol
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_platform_entity_service
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import WrongCredentials

from .const import DOMAIN
from .coordinator import MyenergiConfigEntry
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

ATTR_BOOST_AMOUNT = "amount"
ATTR_BOOST_TIME = "time"
ATTR_BOOST_TARGET = "target"
ATTR_BOOST_WHEN = "when"
ATTR_CHARGE_TARGET = "chargetarget"
BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_AMOUNT): vol.All(
        vol.Coerce(float),
        vol.Range(min=1, max=100),
    ),
}
EDDI_BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_TARGET): str,
    vol.Required(ATTR_BOOST_TIME): vol.Coerce(float),
}
SMART_BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_AMOUNT): vol.All(
        vol.Coerce(float),
        vol.Range(min=1, max=100),
    ),
    vol.Required(ATTR_BOOST_WHEN): str,
}
LIBBI_CHARGE_TARGET_SCHEMA = {
    vol.Required(ATTR_CHARGE_TARGET): vol.All(
        vol.Coerce(float),
        vol.Range(min=0, max=20400),
    )
}

# Action name, its fields, and the select entity method it calls
DEVICE_ACTIONS = (
    ("myenergi_boost", BOOST_SCHEMA, "start_boost"),
    ("myenergi_smart_boost", SMART_BOOST_SCHEMA, "start_smart_boost"),
    ("myenergi_stop_boost", {}, "stop_boost"),
    ("myenergi_unlock", {}, "unlock"),
    ("myenergi_eddi_boost", EDDI_BOOST_SCHEMA, "start_eddi_boost"),
    (
        "myenergi_libbi_charge_target",
        LIBBI_CHARGE_TARGET_SCHEMA,
        "libbi_set_charge_target",
    ),
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


def _once_per_device(method: str, fields: list[str]):
    """Return the handler of a device action.

    A Zappi has two selects, so an action on the whole device reaches both.
    Home Assistant gives both the same call object, and only the first sends.
    """
    last_call: dict = {}

    async def handle(entity, call: ServiceCall) -> None:
        serial = entity.device.serial_number
        if last_call.get(serial) is call:
            return
        last_call[serial] = call
        await getattr(entity, method)(**{field: call.data[field] for field in fields})

    return handle


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register every action of the integration."""
    for action, schema, method in DEVICE_ACTIONS:
        async_register_platform_entity_service(
            hass,
            DOMAIN,
            action,
            entity_domain=SELECT_DOMAIN,
            schema=schema,
            func=_once_per_device(method, [str(field) for field in schema]),
        )
    _async_setup_tariff_services(hass)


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


@callback
def _async_setup_tariff_services(hass: HomeAssistant) -> None:
    """Register the actions that change the account tariff."""

    def get_coordinator():
        coordinators = _tariff_coordinators(hass)
        if not coordinators:
            raise ServiceValidationError(
                "No myenergi account tariff is available. Add the app login under "
                "Reconfigure in the myenergi integration."
            )
        return coordinators[0]

    async def call_with_token(coordinator, action):
        """Run a call with a fresh token.

        pymyenergi renews a rejected token and retries by itself. The sign in is
        inside the try, because a wrong app password is rejected there (#811).
        """
        try:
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
