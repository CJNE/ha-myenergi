"""Test the myenergi actions (services).

Device actions (boost, stop boost, unlock) target a device's select entity.
Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new action, add a row.
"""

from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.myenergi.const import DOMAIN

from . import COMMAND_ERRORS
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


ACTIONS = [
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_boost",
        {"amount": "44"},
        "pymyenergi.zappi.Zappi.start_boost",
        (44,),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_smart_boost",
        {"amount": "11", "when": "12:13:14"},
        "pymyenergi.zappi.Zappi.start_smart_boost",
        (11, "1213"),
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
        ("Heater 1", 44),
    ),
]


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serial", "select", "action", "data", "target", "arguments"),
    [
        pytest.param(
            serial, select, action, data, target, arguments, id=f"{serial}-{action}"
        )
        for serials, select, action, data, target, arguments in ACTIONS
        for serial in serials
    ],
)
async def test_action_sends_command(
    hass: HomeAssistant,
    serial: int,
    select: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """A myenergi action sends its command to the targeted device only."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{select}")
    await assert_command_reaches_device(
        hass,
        target,
        serial,
        arguments,
        lambda: hass.services.async_call(
            DOMAIN,
            action,
            {ATTR_ENTITY_ID: entity_id, **data},
            blocking=True,
        ),
    )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "data", "target"),
    [
        (action, data, target)
        for serials, _, action, data, target, _ in ACTIONS
        if serials is ZAPPIS
    ],
)
async def test_action_on_a_whole_zappi_sends_one_command(
    hass: HomeAssistant, action: str, data: dict, target: str
) -> None:
    """A Zappi has two selects, but an action on the device is sent once each time."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPIS[0]}-charge_mode")
    device_id = er.async_get(hass).async_get(entity_id).device_id

    with patch(target, autospec=True) as sent:
        for times in (1, 2):
            await hass.services.async_call(
                DOMAIN, action, {"device_id": device_id, **data}, blocking=True
            )
            assert sent.call_count == times


@pytest.mark.usefixtures("zappi_3", "init_integration")
@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("myenergi_boost", {"amount": 5}),
        ("myenergi_smart_boost", {"amount": 5, "when": "07:00"}),
        ("myenergi_stop_boost", {}),
    ],
)
async def test_boost_actions_on_a_zappi_3_say_they_cannot_run(
    hass: HomeAssistant, action: str, data: dict
) -> None:
    """A boost action the Zappi 3 would ignore is an error, and sends nothing."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPIS[0]}-charge_mode")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError, match="does not support this action"),
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("select", "action", "data", "message"),
    [
        pytest.param(
            "10000001-operating_mode",
            "myenergi_boost",
            {"amount": 5},
            "This device does not support this action",
            id="zappi-boost-on-eddi",
        ),
        pytest.param(
            "10000021-charge_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": 10},
            "This device does not support this action",
            id="eddi-boost-on-zappi",
        ),
        pytest.param(
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 3", "time": 10},
            "Unknown boost target Heater 3. Use Heater 1, Heater 2, Relay 1 or Relay 2",
            id="unknown-eddi-target",
        ),
    ],
)
async def test_action_that_cannot_run(
    hass: HomeAssistant, select: str, action: str, data: dict, message: str
) -> None:
    """An action that cannot work says why and sends nothing."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{select}")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError) as raised,
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    assert str(raised.value) == message
    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize("mode", ["Fast", "Stopped"])
async def test_boost_outside_eco_says_why(hass: HomeAssistant, mode: str) -> None:
    """A boost the Zappi ignores in Fast or Stopped mode is reported, not silent."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000021-charge_mode")

    with (
        patch(
            "pymyenergi.zappi.Zappi.charge_mode",
            new_callable=PropertyMock,
            return_value=mode,
        ),
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError, match="Eco or Eco\\+"),
    ):
        await hass.services.async_call(
            DOMAIN,
            "myenergi_boost",
            {ATTR_ENTITY_ID: entity_id, "amount": 5},
            blocking=True,
        )

    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "unique_id"),
    [
        pytest.param(
            "myenergi_stop_boost",
            f"{ENTRY}-10000321-charge_mode",
            id="zappi-stop-boost-action",
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    action: str,
    unique_id: str,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        DOMAIN,
        action,
        get_entity_id(hass, SELECT_DOMAIN, unique_id),
        {},
        error,
        message,
    )


async def test_actions_are_registered_without_an_entry(hass: HomeAssistant) -> None:
    """Automations can be checked even while no entry is loaded."""
    assert await async_setup_component(hass, DOMAIN, {})

    assert set(hass.services.async_services_for_domain(DOMAIN)) == {
        "myenergi_boost",
        "myenergi_smart_boost",
        "myenergi_stop_boost",
        "myenergi_unlock",
        "myenergi_eddi_boost",
        "myenergi_libbi_charge_target",
    }


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "action", "data", "target", "arguments"),
    [
        (
            "10000021-charge_mode",
            "myenergi_boost",
            {"amount": "7.5"},
            "pymyenergi.zappi.Zappi.start_boost",
            (7,),
        ),
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 7.5, "when": "7:00"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (7, "0700"),
        ),
        # Without a colon, as some automations write it
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 7, "when": "0700"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (7, "0700"),
        ),
        (
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": "20.0"},
            "pymyenergi.eddi.Eddi.manual_boost",
            ("Heater 1", 20),
        ),
    ],
)
async def test_action_values_have_the_types_the_library_declares(
    hass: HomeAssistant,
    unique_id: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """Text and fractions from an automation are converted as they come in."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{unique_id}")

    with patch(target, autospec=True) as sent:
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    received = sent.call_args.args[1:]
    assert received == arguments
    assert [type(value) for value in received] == [type(value) for value in arguments]


@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.usefixtures("init_integration")
async def test_the_libbi_charge_target_is_a_whole_number(hass: HomeAssistant) -> None:
    """Wh are whole, also when an automation calculates a fraction."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000041-operating_mode")

    with patch("pymyenergi.libbi.Libbi.set_charge_target", autospec=True) as sent:
        await hass.services.async_call(
            DOMAIN,
            "myenergi_libbi_charge_target",
            {ATTR_ENTITY_ID: entity_id, "chargetarget": "1000.5"},
            blocking=True,
        )

    value = sent.call_args.args[1]
    assert (value, type(value)) == (1000, int)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "action", "data"),
    [
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 5, "when": "soon"},
        ),
        (
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": -5},
        ),
    ],
)
async def test_action_refuses_a_value_that_cannot_be_sent(
    hass: HomeAssistant, unique_id: str, action: str, data: dict
) -> None:
    """Home Assistant rejects the action instead of sending something broken."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{unique_id}")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(vol.Invalid),
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    sent.assert_not_called()
