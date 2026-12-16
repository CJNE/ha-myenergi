"""Test a command that the cloud refuses or does not answer.

When a user changes a control while the cloud fails, the error must reach
the user and the entity must keep showing the real value. The next command
works again once the cloud answers.

The requests are stopped in the pymyenergi connection, so the library's own
code runs. The user gets a Home Assistant error with a readable message, not
the library's exception.
"""

from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_OPTION
from homeassistant.const import SERVICE_SELECT_OPTION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import DOMAIN

from . import get_entity_id

ENTRY = "77889900ab"

pytestmark = [
    pytest.mark.usefixtures("init_integration"),
    pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"]),
]

# (domain of the action, action, entity domain, entity unique_id, service data)
CONTROLS = [
    pytest.param(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        SELECT_DOMAIN,
        f"{ENTRY}-10000321-charge_mode",
        {ATTR_OPTION: "Eco"},
        id="zappi-charge-mode",
    ),
    pytest.param(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        NUMBER_DOMAIN,
        f"{ENTRY}-10000321-minimum_green_level",
        {"value": 30},
        id="zappi-minimum-green-level",
    ),
    pytest.param(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        SELECT_DOMAIN,
        f"{ENTRY}-10000001-operating_mode",
        {ATTR_OPTION: "Stopped"},
        id="eddi-operating-mode",
    ),
    pytest.param(
        DOMAIN,
        "myenergi_stop_boost",
        SELECT_DOMAIN,
        f"{ENTRY}-10000321-charge_mode",
        {},
        id="zappi-stop-boost-action",
    ),
]


@pytest.mark.parametrize("domain, service, entity_domain, unique_id, data", CONTROLS)
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            TimeoutException(),
            "The myenergi cloud did not answer in time. Try again later",
        ),
        (
            MyenergiException(503),
            "The myenergi cloud refused the command (SERVICE_MAINTENANCE). Try again later",
        ),
    ],
    ids=["timeout", "server-error"],
)
async def test_failed_command(
    hass: HomeAssistant,
    domain: str,
    service: str,
    entity_domain: str,
    unique_id: str,
    data: dict,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    entity_id = get_entity_id(hass, entity_domain, unique_id)
    before = hass.states.get(entity_id).state
    call = {ATTR_ENTITY_ID: entity_id, **data}

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(side_effect=error)
    ) as failing:
        with pytest.raises(HomeAssistantError) as raised:
            await hass.services.async_call(domain, service, call, blocking=True)
    failing.assert_awaited_once()
    assert str(raised.value) == message
    assert hass.states.get(entity_id).state == before

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(return_value={})
    ) as working:
        await hass.services.async_call(domain, service, call, blocking=True)
    working.assert_awaited_once()
