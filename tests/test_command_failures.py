"""Test a command that the cloud refuses or does not answer.

When a user changes a control while the cloud fails, the error must reach
the user and the entity must keep showing the real value. The next command
works again once the cloud answers.

The requests are stopped in the pymyenergi connection, so the library's own
code runs. The type of the error the user sees is not checked: Home Assistant
should get a clear message instead of the library's exception, and that is
fixed in its own thread.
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
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from . import get_entity_id

ENTRY = "77889900ab"

pytestmark = [
    pytest.mark.usefixtures("init_integration"),
    pytest.mark.parametrize("site", ["sites/two_of_each"]),
]

# (domain, service, entity unique_id, service data, value that differs from today's)
CONTROLS = [
    pytest.param(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        f"{ENTRY}-10000321-charge_mode",
        {ATTR_OPTION: "Eco"},
        id="zappi-charge-mode",
    ),
    pytest.param(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        f"{ENTRY}-10000321-minimum_green_level",
        {"value": 30},
        id="zappi-minimum-green-level",
    ),
    pytest.param(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        f"{ENTRY}-10000001-operating_mode",
        {ATTR_OPTION: "Stopped"},
        id="eddi-operating-mode",
    ),
]


@pytest.mark.parametrize("domain, service, unique_id, data", CONTROLS)
@pytest.mark.parametrize(
    "error",
    [TimeoutException(), MyenergiException(503)],
    ids=["timeout", "server-error"],
)
async def test_failed_command(
    hass: HomeAssistant,
    domain: str,
    service: str,
    unique_id: str,
    data: dict,
    error: Exception,
) -> None:
    """A failed command raises an error, leaves the state alone and can be retried."""
    entity_id = get_entity_id(hass, domain, unique_id)
    before = hass.states.get(entity_id).state
    call = {ATTR_ENTITY_ID: entity_id, **data}

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(side_effect=error)
    ) as failing:
        with pytest.raises(Exception):  # noqa: B017, PT011
            await hass.services.async_call(domain, service, call, blocking=True)
    failing.assert_awaited_once()
    assert hass.states.get(entity_id).state == before

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(return_value={})
    ) as working:
        await hass.services.async_call(domain, service, call, blocking=True)
    working.assert_awaited_once()
