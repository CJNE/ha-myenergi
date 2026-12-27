"""Test the Libbi switch: state and the command it sends.

The real value needs an app login, so tests set it here.
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import SERVICE_TURN_OFF
from homeassistant.const import SERVICE_TURN_ON
from homeassistant.const import STATE_ON
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from syrupy.assertion import SnapshotAssertion

from . import add_existing_libbi_entity
from . import assert_command_reaches_device
from . import get_entity_id
from . import snapshot_entities
from .hub_api import HubApi

LIBBI = 10000041
CHARGE_FROM_GRID = f"77889900ab-{LIBBI}-charge_from_grid"
SET_CHARGE_FROM_GRID = "pymyenergi.libbi.Libbi.set_charge_from_grid"

pytestmark = pytest.mark.parametrize("site", ["libbi1"])


@pytest.fixture(autouse=True)
def charge_from_grid(
    hass: HomeAssistant, mock_config_entry: ConfigEntry
) -> Iterator[None]:
    """Make the Libbi report that charging from the grid is on.

    The switch is one of version 0.4.0: a new install needs the app login for it.
    """
    add_existing_libbi_entity(
        hass,
        mock_config_entry,
        Platform.SWITCH,
        "charge_from_grid",
        "charging_from_the_grid",
    )
    with patch(
        "pymyenergi.libbi.Libbi.charge_from_grid",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("service", "argument"), [(SERVICE_TURN_ON, True), (SERVICE_TURN_OFF, False)]
)
async def test_switch_sends_command(
    hass: HomeAssistant, service: str, argument: bool
) -> None:
    """Turning the switch on or off sends that to the Libbi."""
    entity_id = get_entity_id(hass, SWITCH_DOMAIN, CHARGE_FROM_GRID)

    await assert_command_reaches_device(
        hass,
        SET_CHARGE_FROM_GRID,
        LIBBI,
        (argument,),
        lambda: hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
        ),
    )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
@pytest.mark.parametrize(
    ("error", "message"),
    [
        (TimeoutException(), "did not answer in time"),
        (MyenergiException("Refused"), "Refused"),
    ],
)
async def test_failed_command(
    hass: HomeAssistant, service: str, error: MyenergiException, message: str
) -> None:
    """A failed command shows a clear error and leaves the state alone."""
    entity_id = get_entity_id(hass, SWITCH_DOMAIN, CHARGE_FROM_GRID)

    with (
        patch(SET_CHARGE_FROM_GRID, AsyncMock(side_effect=error)),
        pytest.raises(HomeAssistantError, match=message),
    ):
        await hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )

    assert hass.states.get(entity_id).state == STATE_ON


@pytest.mark.usefixtures("init_integration")
async def test_switch_needs_app_login(hass: HomeAssistant) -> None:
    """Without the app login, charge from grid cannot be set, and the user is told."""
    entity_id = get_entity_id(hass, SWITCH_DOMAIN, CHARGE_FROM_GRID)

    with pytest.raises(ServiceValidationError, match="myenergi app login"):
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every switch entity of the Libbi site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SWITCH
    )
