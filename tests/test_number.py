"""Test myenergi numbers: the command each one sends.

Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new number, add a row.
"""

from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from . import COMMAND_ERRORS
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id

pytestmark = pytest.mark.usefixtures("init_integration")


@pytest.fixture
def site(request: pytest.FixtureRequest) -> str:
    """Use the site with two of each device, unless a test picks another."""
    return getattr(request, "param", "eddi2_harvi2_zappi2")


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


LIBBI = 20000001
LIBBI_CHARGE_TARGET = f"{ENTRY}-{LIBBI}-Charge-Target"
LIBBI_SET_TARGET = "pymyenergi.libbi.Libbi.set_charge_target"


@pytest.fixture
def libbi_target_kwh(request: pytest.FixtureRequest) -> float | None:
    """The charge target (kWh) the Libbi reports; None means no app login."""
    return getattr(request, "param", None)


@pytest.fixture
def mock_myenergi(mock_myenergi: None, libbi_target_kwh: float | None):
    """Also give a Libbi the charge target above, which needs an app login to read."""
    with patch(
        "pymyenergi.libbi.Libbi.charge_target",
        new_callable=PropertyMock,
        return_value=libbi_target_kwh,
    ):
        yield


@pytest.mark.parametrize("site", ["libbi_20kwh"], indirect=True)
@pytest.mark.parametrize(
    ("libbi_target_kwh", "percent"),
    [
        pytest.param(12.88, "70", id="12880Wh-is-70"),
        pytest.param(18.4, "100", id="18400Wh-is-100"),
    ],
    indirect=["libbi_target_kwh"],
)
async def test_libbi_charge_target_percent_of_usable_capacity(
    hass: HomeAssistant, percent: str
) -> None:
    """The percentage is of the usable capacity (92/102 of mbc), as in the myenergi app."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    assert hass.states.get(entity_id).state == percent


@pytest.mark.parametrize("site", ["libbi_20kwh"], indirect=True)
async def test_libbi_charge_target_unknown_without_app_login(
    hass: HomeAssistant,
) -> None:
    """Without an app login the target is unknown, not 0 or an error."""
    entity_id = get_entity_id(hass, NUMBER_DOMAIN, LIBBI_CHARGE_TARGET)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["libbi_20kwh"], indirect=True)
@pytest.mark.parametrize("libbi_target_kwh", [12.88], indirect=True)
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
