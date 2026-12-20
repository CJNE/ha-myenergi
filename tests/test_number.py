"""Test myenergi numbers: the command each one sends.

Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new number, add a row.
"""

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from . import COMMAND_ERRORS
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id

pytestmark = [
    pytest.mark.usefixtures("init_integration"),
    pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"]),
]

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


NUMBER_COMMANDS = [
    (
        ZAPPIS,
        "minimum_green_level",
        58,
        "pymyenergi.zappi.Zappi.set_minimum_green_level",
        (58,),
    ),
    (ZAPPIS, "device_priority", 2, "pymyenergi.zappi.Zappi.set_priority", (2,)),
    (EDDIS, "device_priority", 3, "pymyenergi.eddi.Eddi.set_priority", (3,)),
    (
        EDDIS,
        "heater_priority",
        2,
        "pymyenergi.eddi.Eddi.set_heater_priority",
        ("heater2",),
    ),
]


@pytest.mark.parametrize(
    ("serial", "unique_id", "value", "target", "arguments"),
    [
        pytest.param(
            serial, unique_id, value, target, arguments, id=f"{serial}-{unique_id}"
        )
        for serials, unique_id, value, target, arguments in NUMBER_COMMANDS
        for serial in serials
    ],
)
async def test_number_sends_command(
    hass: HomeAssistant,
    serial: int,
    unique_id: str,
    value: float,
    target: str,
    arguments: tuple,
) -> None:
    """Setting a number sends the new value to that device only."""
    entity_id = get_entity_id(hass, "number", f"{ENTRY}-{serial}-{unique_id}")
    await assert_command_reaches_device(
        hass,
        target,
        serial,
        arguments,
        lambda: hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": value},
            blocking=True,
        ),
    )


@pytest.mark.parametrize(
    ("unique_id", "value"),
    [
        pytest.param(
            f"{ENTRY}-10000321-minimum_green_level", 30, id="zappi-minimum-green-level"
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    unique_id: str,
    value: float,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        get_entity_id(hass, NUMBER_DOMAIN, unique_id),
        {"value": value},
        error,
        message,
    )
