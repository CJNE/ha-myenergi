"""Test myenergi numbers: the command each one sends.

Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new number, add a row.
"""

import asyncio
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from . import COMMAND_ERRORS
from . import REMOVED
from . import add_existing_libbi_entity
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id
from . import snapshot_entities
from .hub_api import HubApi

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        pytest.param(0, "0", id="zero"),
        pytest.param(58, "58", id="level"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_minimum_green_level(
    hass: HomeAssistant, set_device_field, level, expected: str
) -> None:
    """The level the Zappi sends, and unknown (not -1) when it sends none."""
    await set_device_field(ZAPPIS[0], "mgl", level)

    entity_id = get_entity_id(
        hass, "number", f"{ENTRY}-{ZAPPIS[0]}-minimum_green_level"
    )
    assert hass.states.get(entity_id).state == expected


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


@pytest.mark.usefixtures("init_integration")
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
@pytest.mark.usefixtures("init_integration")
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


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "value"),
    [
        pytest.param(
            f"{ENTRY}-10000321-minimum_green_level", 30, id="zappi-minimum-green-level"
        ),
    ],
)
@COMMAND_ERRORS
@pytest.mark.usefixtures("init_integration")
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
        is_setting=True,
    )


@pytest.mark.usefixtures("init_integration")
async def test_commands_are_sent_one_at_a_time(hass: HomeAssistant) -> None:
    """One action on two Zappis waits for the first command before the second."""
    entity_ids = [
        get_entity_id(hass, "number", f"{ENTRY}-{serial}-minimum_green_level")
        for serial in ZAPPIS
    ]
    running: list[int] = []
    most_at_once = 0

    async def slow_command(device, level) -> None:
        nonlocal most_at_once
        running.append(device.serial_number)
        most_at_once = max(most_at_once, len(running))
        await asyncio.sleep(0)
        running.remove(device.serial_number)

    with patch(
        "pymyenergi.zappi.Zappi.set_minimum_green_level",
        autospec=True,
        side_effect=slow_command,
    ) as command:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_ids, "value": 50},
            blocking=True,
        )

    assert command.call_count == 2
    assert most_at_once == 1


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every number entity of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.NUMBER
    )


@pytest.mark.usefixtures("existing_charge_target")
@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every number entity of the Libbi site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.NUMBER
    )


LIBBI = 10000041
LIBBI_CHARGE_TARGET = f"{ENTRY}-{LIBBI}-Charge-Target"
LIBBI_SET_TARGET = "pymyenergi.libbi.Libbi.set_charge_target"


@pytest.fixture
def libbi_charge_target(request: pytest.FixtureRequest):
    """Give the Libbi this charge target (kWh). None means no app login, as in most installs.

    The real value needs an app login, so tests set it here. Put this fixture
    before init_integration in usefixtures, so it is in place during setup.
    """
    target = getattr(request, "param", None)
    with patch(
        "pymyenergi.libbi.Libbi.charge_target",
        new_callable=PropertyMock,
        return_value=target,
    ):
        yield target


@pytest.fixture
def existing_charge_target(hass: HomeAssistant, mock_config_entry: ConfigEntry) -> None:
    """The charge target of version 0.4.0; put this before init_integration."""
    add_existing_libbi_entity(
        hass, mock_config_entry, Platform.NUMBER, "Charge-Target", "charge_target"
    )


@pytest.fixture
def libbi_without_size():
    """A Libbi that does not send its battery size."""
    with patch(
        "pymyenergi.libbi.Libbi.battery_size",
        new_callable=PropertyMock,
        return_value=None,
    ):
        yield


LIBBI_SITE = pytest.mark.parametrize("site", ["libbi1"])
LIBBI_SETUP = pytest.mark.usefixtures(
    "libbi_charge_target", "existing_charge_target", "init_integration"
)


@LIBBI_SITE
@LIBBI_SETUP
@pytest.mark.parametrize("libbi_charge_target", [12.88, 18.4], indirect=True)
async def test_libbi_charge_target_percent_of_usable_capacity(
    hass: HomeAssistant, libbi_charge_target: float
) -> None:
    """The percentage is of the usable capacity (92/102 of mbc), as in the myenergi app.

    12880 Wh is 70% and 18400 Wh is 100% of a 20 kWh Libbi (mbc 20400).
    """
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    expected = {12.88: "70", 18.4: "100"}[libbi_charge_target]
    assert hass.states.get(entity_id).state == expected


@LIBBI_SITE
@LIBBI_SETUP
async def test_libbi_charge_target_unknown_without_app_login(
    hass: HomeAssistant,
) -> None:
    """Without an app login the target is unknown, not 0 or an error."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@LIBBI_SITE
@pytest.mark.parametrize("libbi_charge_target", [12.88], indirect=True)
@pytest.mark.usefixtures(
    "libbi_charge_target", "libbi_without_size", "existing_charge_target"
)
async def test_libbi_charge_target_unknown_without_battery_size(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Without the battery size there is no percentage to show."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@LIBBI_SITE
@LIBBI_SETUP
@pytest.mark.parametrize("libbi_charge_target", [12.88], indirect=True)
@pytest.mark.parametrize(("percent", "watt_hours"), [(70, 12880), (100, 18400)])
async def test_libbi_sets_charge_target_in_usable_capacity(
    hass: HomeAssistant, percent: int, watt_hours: int
) -> None:
    """Setting a percentage sends Wh of the usable capacity (92/102 of mbc)."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    await assert_command_reaches_device(
        hass,
        LIBBI_SET_TARGET,
        LIBBI,
        (watt_hours,),
        lambda: hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": percent},
            blocking=True,
        ),
    )


@LIBBI_SITE
@LIBBI_SETUP
@pytest.mark.parametrize("libbi_charge_target", [12.88], indirect=True)
async def test_libbi_charge_target_needs_app_login(hass: HomeAssistant) -> None:
    """Without the app login the target cannot be set, and the user is told."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)

    with pytest.raises(ServiceValidationError, match="myenergi app login"):
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": 70},
            blocking=True,
        )


@LIBBI_SITE
@pytest.mark.usefixtures(
    "libbi_without_size", "existing_charge_target", "init_integration"
)
async def test_libbi_charge_target_cannot_be_set_without_battery_size(
    hass: HomeAssistant,
) -> None:
    """The percentage cannot be turned into Wh, so the user gets an error."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)

    with (
        patch(LIBBI_SET_TARGET) as command,
        pytest.raises(ServiceValidationError, match="does not support this action"),
    ):
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, "value": 70},
            blocking=True,
        )

    command.assert_not_called()
