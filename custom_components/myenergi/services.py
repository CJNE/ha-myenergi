"""Actions (services) of the myenergi integration.

They are registered at startup, so automations can be checked even while no
entry is loaded.
"""

import datetime
import logging
from collections.abc import Awaitable
from collections.abc import Callable
from typing import Any

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core import ServiceResponse
from homeassistant.core import SupportsResponse
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.service import async_register_platform_entity_service
from homeassistant.util import dt as dt_util

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import DOMAIN
from .coordinator import MyenergiTariffDataUpdateCoordinator
from .select import MyenergiSettingSelect
from .tariff import main_unit

ATTR_BOOST_AMOUNT = "amount"
ATTR_BOOST_TIME = "time"
ATTR_BOOST_TARGET = "target"
ATTR_BOOST_WHEN = "when"
ATTR_CHARGE_TARGET = "chargetarget"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DATE = "date"


def _whole_number(*checks: vol.Range) -> vol.All:
    """A number or its text, handed on as the int the library takes.

    A fraction is cut off, as automations have always had it.
    """
    return vol.All(vol.Coerce(float), *checks, vol.Coerce(int))


def _ready_by(value: object) -> datetime.time:
    """A time such as "07:00", "7:00" or "07:00:00", also "0700" without colon."""
    text = cv.string(value)
    if len(text) in (3, 4) and text.isdecimal():
        text = f"{text[:-2]}:{text[-2:]}"
    return cv.time(text)


BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_AMOUNT): _whole_number(vol.Range(min=1, max=100)),
}
EDDI_BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_TARGET): str,
    vol.Required(ATTR_BOOST_TIME): _whole_number(vol.Range(min=0)),
}
SMART_BOOST_SCHEMA = {
    vol.Required(ATTR_BOOST_AMOUNT): _whole_number(vol.Range(min=1, max=100)),
    vol.Required(ATTR_BOOST_WHEN): _ready_by,
}
LIBBI_CHARGE_TARGET_SCHEMA = {
    vol.Required(ATTR_CHARGE_TARGET): _whole_number(vol.Range(min=0, max=20400)),
}

GET_PRICES_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): str,
        vol.Optional(ATTR_DATE): cv.date,
    }
)

# Action name, its fields, and the select entity method it calls
DEVICE_ACTIONS: tuple[tuple[str, dict[vol.Marker, Any], str], ...] = (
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


def _once_per_device(
    method: str, fields: list[str]
) -> Callable[[MyenergiSettingSelect, ServiceCall], Awaitable[None]]:
    """Return the handler of a device action.

    A Zappi has two selects, so an action on the whole device reaches both.
    Home Assistant gives both the same call object, and only the first sends.
    """
    last_call: dict[int, ServiceCall] = {}

    async def handle(entity: MyenergiSettingSelect, call: ServiceCall) -> None:
        serial = entity.device.serial_number
        if last_call.get(serial) is call:
            return
        last_call[serial] = call
        await getattr(entity, method)(**{field: call.data[field] for field in fields})

    return handle


def _error[ErrorT: HomeAssistantError](kind: type[ErrorT], key: str) -> ErrorT:
    """An error with a translated message."""
    return kind(translation_domain=DOMAIN, translation_key=key)


def _tariff_coordinator(
    hass: HomeAssistant, entry_id: str | None
) -> MyenergiTariffDataUpdateCoordinator:
    """The tariff of the chosen account, or of the only one."""
    tariffs: dict[str, MyenergiTariffDataUpdateCoordinator] = {
        entry.entry_id: entry.runtime_data.tariff
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if entry.runtime_data.tariff is not None
    }
    # Also count accounts that are not loaded, so no other one answers for them
    accounts = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN, include_disabled=False)
        if entry.data.get(CONF_APP_EMAIL) and entry.data.get(CONF_APP_PASSWORD)
    ]
    if entry_id is None and len(accounts) > 1:
        raise _error(ServiceValidationError, "which_tariff_account")
    if entry_id is None and tariffs:
        entry_id = next(iter(tariffs))
    if entry_id not in tariffs:
        raise _error(ServiceValidationError, "no_tariff_account")
    return tariffs[entry_id]


async def _async_get_prices(call: ServiceCall) -> ServiceResponse:
    """The half-hour import prices of one day, per kWh."""
    coordinator = _tariff_coordinator(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    day = call.data.get(ATTR_DATE) or dt_util.now().date()
    if not coordinator.data:
        raise _error(HomeAssistantError, "prices_not_read")
    try:
        prices = await coordinator.async_prices(day)
    except Exception as exception:
        # Everything: the user gets one readable error, the debug log has the cause
        _LOGGER.debug("myenergi prices for %s failed: %s", day, exception)
        raise _error(HomeAssistantError, "prices_not_read") from exception
    return {
        "prices": [
            {
                "start": price.start.isoformat(),
                "end": price.end.isoformat(),
                "price": main_unit(price.value),
            }
            for price in prices
        ]
    }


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
    hass.services.async_register(
        DOMAIN,
        "get_prices",
        _async_get_prices,
        schema=GET_PRICES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
