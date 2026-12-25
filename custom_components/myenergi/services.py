"""Actions (services) of the myenergi integration.

They are registered at startup, so automations can be checked even while no
entry is loaded.
"""

import datetime
import logging

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core import callback
from homeassistant.helpers.service import async_register_platform_entity_service

from .const import DOMAIN

ATTR_BOOST_AMOUNT = "amount"
ATTR_BOOST_TIME = "time"
ATTR_BOOST_TARGET = "target"
ATTR_BOOST_WHEN = "when"
ATTR_CHARGE_TARGET = "chargetarget"


def _whole_number(*checks) -> vol.All:
    """A number or its text, handed on as the int the library takes.

    A fraction is cut off, as automations have always had it.
    """
    return vol.All(vol.Coerce(float), *checks, vol.Coerce(int))


def _ready_by(value) -> datetime.time:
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
