"""Test that every control sends the right command to the right device.

Each row is one thing a user can change in Home Assistant: the entity, the
action, and the pymyenergi method that must be called with these arguments on
this device. Rows run on the two_of_each site, once per device of that kind, so a
change that reaches the wrong device fails.

To cover a new control, add a row.
"""

from unittest.mock import patch

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_OPTION
from homeassistant.const import SERVICE_SELECT_OPTION
from homeassistant.core import HomeAssistant

from custom_components.myenergi.const import DOMAIN

from . import get_entity_id

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


async def _assert_calls_device(
    hass: HomeAssistant,
    target: str,
    serial: int,
    method: str,
    arguments: tuple,
    call,
) -> None:
    """Run call() and check that only this device received the command."""
    with patch(target, autospec=True) as mocked:
        await call()
        await hass.async_block_till_done()

    mocked.assert_called_once()
    device, *received = mocked.call_args.args
    assert device.serial_number == serial
    assert tuple(received) == arguments
    assert not mocked.call_args.kwargs


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serials", "unique_id", "option", "target", "arguments"),
    [
        (
            ZAPPIS,
            "charge_mode",
            "Eco+",
            "pymyenergi.zappi.Zappi.set_charge_mode",
            ("Eco+",),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "Fast",
            "pymyenergi.zappi.Zappi.set_charge_mode",
            ("Fast",),
        ),
        (
            ZAPPIS,
            "phase_setting_select",
            "1",
            "pymyenergi.zappi.Zappi.set_phase_setting",
            ("1",),
        ),
        (
            ZAPPIS,
            "phase_setting_select",
            "auto",
            "pymyenergi.zappi.Zappi.set_phase_setting",
            ("auto",),
        ),
        (
            EDDIS,
            "operating_mode",
            "Stopped",
            "pymyenergi.eddi.Eddi.set_operating_mode",
            ("Stopped",),
        ),
        (
            EDDIS,
            "operating_mode",
            "Normal",
            "pymyenergi.eddi.Eddi.set_operating_mode",
            ("Normal",),
        ),
    ],
)
async def test_select_sends_command(
    hass: HomeAssistant,
    serials: list[int],
    unique_id: str,
    option: str,
    target: str,
    arguments: tuple,
) -> None:
    """Choosing an option on a select sends that option to that device only."""
    for serial in serials:
        entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{unique_id}")
        await _assert_calls_device(
            hass,
            target,
            serial,
            target,
            arguments,
            lambda entity_id=entity_id: hass.services.async_call(
                SELECT_DOMAIN,
                SERVICE_SELECT_OPTION,
                {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
                blocking=True,
            ),
        )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serials", "unique_id", "value", "target", "arguments"),
    [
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
    ],
)
async def test_number_sends_command(
    hass: HomeAssistant,
    serials: list[int],
    unique_id: str,
    value: float,
    target: str,
    arguments: tuple,
) -> None:
    """Setting a number sends the new value to that device only."""
    for serial in serials:
        entity_id = get_entity_id(hass, "number", f"{ENTRY}-{serial}-{unique_id}")
        await _assert_calls_device(
            hass,
            target,
            serial,
            target,
            arguments,
            lambda entity_id=entity_id: hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: entity_id, "value": value},
                blocking=True,
            ),
        )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serials", "select", "action", "data", "target", "arguments"),
    [
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_boost",
            {"amount": "44"},
            "pymyenergi.zappi.Zappi.start_boost",
            (44.0,),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_smart_boost",
            {"amount": "11", "when": "12:13:14"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (11.0, "1213"),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_stop_boost",
            {},
            "pymyenergi.zappi.Zappi.stop_boost",
            (),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_unlock",
            {},
            "pymyenergi.zappi.Zappi.unlock",
            (),
        ),
        (
            EDDIS,
            "operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": 44},
            "pymyenergi.eddi.Eddi.manual_boost",
            ("Heater 1", 44.0),
        ),
    ],
)
async def test_action_sends_command(
    hass: HomeAssistant,
    serials: list[int],
    select: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """A myenergi action sends its command to the targeted device only."""
    for serial in serials:
        entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{select}")
        await _assert_calls_device(
            hass,
            target,
            serial,
            target,
            arguments,
            lambda entity_id=entity_id: hass.services.async_call(
                DOMAIN,
                action,
                {ATTR_ENTITY_ID: entity_id, **data},
                blocking=True,
            ),
        )
