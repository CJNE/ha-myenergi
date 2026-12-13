"""Test what users see when the myenergi cloud or a device stops reporting.

None of these situations may raise an exception from an entity or log a
traceback. Entities go unavailable while there is no data and come back on
their own once data returns.
"""

import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import DOMAIN

from . import get_entity_id
from . import load_fixture_json

TEST_HUB_SENSOR_POWER_GRID = ("sensor", "77889900ab-hub-test_username-power_grid")
TEST_ZAPPI_SELECT_CHARGE_MODE = ("select", "77889900ab-16042300-charge_mode")


async def _next_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run the next scheduled poll of the myenergi cloud.

    Refreshing the coordinator directly keeps the tests independent of how
    each Home Assistant version schedules its timers.
    """
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()


def _states(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the state of every enabled entity of the config entry."""
    return {
        entity.entity_id: hass.states.get(entity.entity_id).state
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if not entity.disabled
    }


def _problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return warnings and errors logged by the integration or pymyenergi."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
    ]


def _tracebacks(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return warnings and errors that carry a traceback."""
    return [record.getMessage() for record in _problems(caplog) if record.exc_info]


@pytest.mark.parametrize(
    "error",
    [TimeoutException, ConnectionError, ValueError("unexpected body")],
)
async def test_cloud_unavailable_makes_entities_unavailable(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
    error: Exception,
) -> None:
    """When the cloud fails, every entity goes unavailable without a traceback."""
    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=error):
        await _next_update(hass, init_integration)

    states = _states(hass, init_integration)
    assert states
    assert set(states.values()) == {STATE_UNAVAILABLE}
    assert _tracebacks(caplog) == []


async def test_cloud_failure_is_logged_once(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A long outage logs one line, not one per poll."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
    ):
        for _ in range(3):
            await _next_update(hass, init_integration)

    assert len(_problems(caplog)) == 1


async def test_entities_recover_after_outage(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """Once the cloud answers again, entities show their values again."""
    before = _states(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
    ):
        await _next_update(hass, init_integration)

    await _next_update(hass, init_integration)

    assert _states(hass, init_integration) == before
    state = hass.states.get(get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID))
    assert state.state == "4429"
    assert _tracebacks(caplog) == []


async def test_device_missing_from_response(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A device that drops out of the response causes no errors."""
    data = load_fixture_json("client")
    data["devices"] = [group for group in data["devices"] if "zappi" not in group]

    with patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=data):
        await _next_update(hass, init_integration)

    assert hass.states.get(get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE))
    assert _tracebacks(caplog) == []


async def test_device_with_missing_fields(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A device that reports only its serial number causes no errors."""
    data = load_fixture_json("client")
    for group in data["devices"]:
        for kind in ("eddi", "zappi", "harvi"):
            if kind in group:
                group[kind] = [
                    {"sno": device["sno"], "deviceClass": device.get("deviceClass")}
                    for device in group[kind]
                ]

    with patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=data):
        await _next_update(hass, init_integration)

    assert _tracebacks(caplog) == []
    assert all(state is not None for state in _states(hass, init_integration).values())
