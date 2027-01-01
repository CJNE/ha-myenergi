"""Test the switches: state and the command each one sends.

The value of charge from grid needs an app login, so tests set it here.
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import SERVICE_TURN_OFF
from homeassistant.const import SERVICE_TURN_ON
from homeassistant.const import STATE_OFF
from homeassistant.const import STATE_ON
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import DOMAIN

from . import assert_command_reaches_device
from . import get_entity_id
from . import load_diagnostics
from . import next_poll
from . import set_up
from . import snapshot_entities
from .hub_api import HubApi

LIBBI = 10000041
CHARGE_FROM_GRID = f"77889900ab-{LIBBI}-charge_from_grid"
SET_CHARGE_FROM_GRID = "pymyenergi.libbi.Libbi.set_charge_from_grid"
ZAPPI = 10000321
POWERED_BY_LIBBI = f"77889900ab-{ZAPPI}-battery_discharge_enabled"
SET_POWERED_BY_LIBBI = "pymyenergi.zappi.Zappi.set_battery_discharge"

pytestmark = pytest.mark.parametrize("site", ["libbi1"])


@pytest.fixture(autouse=True)
def charge_from_grid() -> Iterator[None]:
    """Make the Libbi report that charging from the grid is on."""
    with patch(
        "pymyenergi.libbi.Libbi.charge_from_grid",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture
def zappi(site_data: dict) -> dict:
    """Add a Zappi to the site with the Libbi, and return what it reports."""
    recorded = load_diagnostics("zappi1")["devices"]
    zappi: dict = next(group["zappi"][0] for group in recorded if group.get("zappi"))
    site_data["devices"].insert(0, {"zappi": [zappi]})
    return zappi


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


@pytest.mark.usefixtures("zappi", "init_integration")
@pytest.mark.parametrize(
    ("service", "argument"), [(SERVICE_TURN_ON, True), (SERVICE_TURN_OFF, False)]
)
async def test_powered_by_libbi_sends_command(
    hass: HomeAssistant, service: str, argument: bool
) -> None:
    """Turning "Powered by Libbi" on or off sends that to the Zappi."""
    entity_id = get_entity_id(hass, SWITCH_DOMAIN, POWERED_BY_LIBBI)

    await assert_command_reaches_device(
        hass,
        SET_POWERED_BY_LIBBI,
        ZAPPI,
        (argument,),
        lambda: hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
        ),
    )


# The Zappi has to be there before the integration is set up
@pytest.mark.usefixtures("zappi", "init_integration")
async def test_powered_by_libbi_waits_for_the_zappi(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    zappi: dict,
) -> None:
    """The choice is shown until the Zappi reports it, as with other settings."""
    entity_id = get_entity_id(hass, SWITCH_DOMAIN, POWERED_BY_LIBBI)
    assert hass.states.get(entity_id).state == STATE_OFF

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )

    assert f"/cgi-batt-discharge-Z{ZAPPI}-true" in mock_myenergi.requests
    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes["reported_value"] is False

    zappi["batteryDischargeEnabled"] = True
    await next_poll(hass, freezer)

    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert "reported_value" not in state.attributes


async def test_powered_by_libbi_is_disabled_without_a_libbi(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: ConfigEntry,
    site_data: dict,
    zappi: dict,
) -> None:
    """Without a Libbi the switch has no use, so it starts disabled."""
    site_data["devices"] = [
        group for group in site_data["devices"] if not group.get("libbi")
    ]

    await set_up(hass, mock_config_entry, site_data)

    entry = entity_registry.async_get(
        get_entity_id(hass, SWITCH_DOMAIN, POWERED_BY_LIBBI)
    )
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_no_powered_by_libbi_without_the_value(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: ConfigEntry,
    site_data: dict,
    zappi: dict,
) -> None:
    """A Zappi that does not report the setting gets no switch for it."""
    del zappi["batteryDischargeEnabled"]

    await set_up(hass, mock_config_entry, site_data)

    assert not entity_registry.async_get_entity_id(
        SWITCH_DOMAIN, DOMAIN, POWERED_BY_LIBBI
    )


@pytest.mark.usefixtures("zappi")
async def test_entities_with_a_zappi(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """A Zappi next to a Libbi gets its switch enabled, with these details."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SWITCH
    )
