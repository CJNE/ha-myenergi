"""Test myenergi binary sensors: the registry entry and state of each one."""

from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF
from homeassistant.const import STATE_ON
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import CONF_USERNAME

from . import REMOVED
from . import get_entity_id
from . import set_up_with_app_login
from . import snapshot_entities
from .account_api import AccountApi
from .account_api import half_hour_prices
from .const import MOCK_CONFIG
from .hub_api import HubApi

ZAPPI = 10000021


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
