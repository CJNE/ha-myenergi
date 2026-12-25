"""Test myenergi binary sensors: the registry entry and state of each one."""

from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF
from homeassistant.const import STATE_ON
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pymyenergi.exceptions import TimeoutException
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import CONF_USERNAME

from . import REMOVED
from . import find_device
from . import get_entity_id
from . import next_poll
from . import set_up_with_app_login
from . import snapshot_entities
from . import without_devices
from .account_api import AccountApi
from .account_api import half_hour_prices
from .const import MOCK_CONFIG
from .hub_api import HubApi

ZAPPI = 10000021
CONNECTION = f"77889900ab-{ZAPPI}-connection"
CLOUD_CONNECTION = f"77889900ab-hub-{MOCK_CONFIG[CONF_USERNAME]}-cloud_connection"


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every binary sensor entity of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.BINARY_SENSOR
    )


async def test_zappi_manual_boost(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """The "Manual boost" binary sensor follows the Zappi's `bsm` field."""
    entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-bsm")
    assert hass.states.get(entity_id).state == STATE_OFF

    await set_device_field(ZAPPI, "bsm", 1)
    assert hass.states.get(entity_id).state == STATE_ON


@pytest.mark.parametrize("flag", ["bss", "bst"])
async def test_zappi_smart_and_timed_boost(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field, flag: str
) -> None:
    """The "Smart boost" and "Timed boost" binary sensors follow their flag."""
    entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-{flag}")

    await set_device_field(ZAPPI, flag, 0)
    assert hass.states.get(entity_id).state == STATE_OFF

    await set_device_field(ZAPPI, flag, 1)
    assert hass.states.get(entity_id).state == STATE_ON


@pytest.mark.parametrize(
    ("pst", "plugged_in", "charging"),
    [
        pytest.param("A", STATE_OFF, STATE_OFF, id="unplugged"),
        pytest.param("B1", STATE_ON, STATE_OFF, id="connected"),
        pytest.param("B2", STATE_ON, STATE_OFF, id="waiting-for-ev"),
        pytest.param("C1", STATE_ON, STATE_OFF, id="ready-to-charge"),
        pytest.param("C2", STATE_ON, STATE_ON, id="charging"),
        pytest.param("F", STATE_UNKNOWN, STATE_OFF, id="fault"),
        pytest.param("X", STATE_UNKNOWN, STATE_OFF, id="unknown-code"),
    ],
)
async def test_zappi_plugged_in_and_charging(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    pst: str,
    plugged_in: str,
    charging: str,
) -> None:
    """The "Plugged in" and "Charging" binary sensors follow the plug state."""
    await set_device_field(ZAPPI, "pst", pst)

    for key, expected in (("plugged_in", plugged_in), ("is_charging", charging)):
        entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-{key}")
        assert hass.states.get(entity_id).state == expected


@pytest.mark.parametrize(
    ("zsh", "expected"),
    [
        pytest.param(12, STATE_OFF, id="charging"),
        pytest.param(21, STATE_ON, id="wrong-cable"),
        pytest.param(34, STATE_ON, id="wrong-hardware"),
        pytest.param(57, STATE_ON, id="master-lost"),
        pytest.param(58, STATE_ON, id="grid-ct-lost"),
        pytest.param(999, STATE_OFF, id="unknown-code"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_zappi_problem(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    zsh,
    expected: str,
) -> None:
    """The "Problem" binary sensor is on while the Zappi reports a fault."""
    await set_device_field(ZAPPI, "zsh", zsh)
    entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-problem")
    assert hass.states.get(entity_id).state == expected


def _zappi_reports_now(hub: HubApi) -> None:
    """Let the Zappi send a report at this moment: `dat` and `tim` in UTC."""
    now = dt_util.utcnow()
    find_device(hub.site, "zappi", ZAPPI).update(
        dat=now.strftime("%d-%m-%Y"), tim=now.strftime("%H:%M:%S")
    )


async def test_device_connection(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """The "Connection" binary sensor is off once the last report is 10 minutes old.

    A shorter silence changes nothing, and the next report turns it on again.
    """
    entity_id = get_entity_id(hass, "binary_sensor", CONNECTION)
    _zappi_reports_now(mock_myenergi)

    await next_poll(hass, freezer, timedelta(minutes=9))
    assert hass.states.get(entity_id).state == STATE_ON

    await next_poll(hass, freezer, timedelta(minutes=1))
    assert hass.states.get(entity_id).state == STATE_OFF

    _zappi_reports_now(mock_myenergi)
    await next_poll(hass, freezer)
    assert hass.states.get(entity_id).state == STATE_ON


async def test_device_connection_without_a_time(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """Without the time of the last report, "Connection" is unknown."""
    await set_device_field(ZAPPI, "tim", REMOVED)

    entity_id = get_entity_id(hass, "binary_sensor", CONNECTION)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_connection_of_a_device_the_cloud_leaves_out(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """A device that is gone from the replies is disconnected, not unavailable."""
    _zappi_reports_now(mock_myenergi)
    await next_poll(hass, freezer)
    mock_myenergi.site = without_devices(mock_myenergi.site, "zappi")

    await next_poll(hass, freezer)
    await next_poll(hass, freezer, timedelta(minutes=10))

    plugged_in = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-plugged_in")
    assert hass.states.get(plugged_in).state == STATE_UNAVAILABLE
    connection = get_entity_id(hass, "binary_sensor", CONNECTION)
    assert hass.states.get(connection).state == STATE_OFF


async def test_connections_during_an_outage(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """When a poll fails "Cloud connection" is off, and a device's is unavailable.

    Without the cloud nobody knows whether the device is still connected.
    """
    cloud = get_entity_id(hass, "binary_sensor", CLOUD_CONNECTION)
    device = get_entity_id(hass, "binary_sensor", CONNECTION)
    assert hass.states.get(cloud).state == STATE_ON

    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException):
        await next_poll(hass, freezer)
    assert hass.states.get(cloud).state == STATE_OFF
    assert hass.states.get(device).state == STATE_UNAVAILABLE

    await next_poll(hass, freezer)
    assert hass.states.get(cloud).state == STATE_ON
    assert hass.states.get(device).state != STATE_UNAVAILABLE


@pytest.mark.parametrize(("published", "state"), [(False, STATE_OFF), (True, STATE_ON)])
async def test_prices_for_tomorrow(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    published: bool,
    state: str,
) -> None:
    """On once myenergi has published the prices of tomorrow."""
    today = date(2026, 12, 23)
    days = [today, today + timedelta(days=1)] if published else [today]
    account_api.prices = {
        day.isoformat(): half_hour_prices(day, 14.001) for day in days
    }
    freezer.move_to(datetime.combine(today, time(15), dt_util.DEFAULT_TIME_ZONE))

    await set_up_with_app_login(hass)

    unique_id = f"77889900ab-{MOCK_CONFIG[CONF_USERNAME]}-tomorrow_prices"
    entity_id = get_entity_id(hass, "binary_sensor", unique_id)
    assert hass.states.get(entity_id).state == state
