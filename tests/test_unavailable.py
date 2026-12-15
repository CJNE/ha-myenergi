"""Test what users see when the myenergi cloud is unavailable.

An outage may not raise an exception from an entity or log a traceback.
Entities go unavailable while there is no data and come back on their own
once the cloud answers again.
"""

import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import DOMAIN

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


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


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutException(), "TimeoutException"),
        (MyenergiException(503), "SERVICE_MAINTENANCE"),
    ],
)
async def test_cloud_unavailable(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
    error: Exception,
    reason: str,
) -> None:
    """During an outage every entity is unavailable and it is logged once.

    The log line names the cause and has no traceback, and repeated failed
    polls add no new lines (quality scale rule log-when-unavailable).
    pymyenergi raises its exceptions without a message, so the cause comes
    from the exception's type or HTTP status text.
    """
    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=error):
        for _ in range(3):
            await _next_update(hass, init_integration)

    assert set(_states(hass, init_integration).values()) == {STATE_UNAVAILABLE}
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    assert problems[0].getMessage().endswith(f"myenergi update failed: {reason}")


async def test_entities_recover_after_outage(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Once the cloud answers again, entities show their values again."""
    before = _states(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
    ):
        await _next_update(hass, init_integration)

    await _next_update(hass, init_integration)

    assert _states(hass, init_integration) == before
    assert STATE_UNAVAILABLE not in before.values()


async def test_second_outage_is_logged_again(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """Each outage is logged once, and so is each recovery.

    After the cloud recovers, a later outage logs a new line, so the log shows
    every outage and when it ended.
    """
    for _ in range(2):
        with patch(
            "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
        ):
            await _next_update(hass, init_integration)
            await _next_update(hass, init_integration)
        await _next_update(hass, init_integration)

    logged = [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == "custom_components.myenergi"
        and record.levelno >= logging.INFO
    ]
    outage = (
        logging.ERROR,
        "Error fetching myenergi data: myenergi update failed: TimeoutException",
    )
    recovered = (logging.INFO, "Fetching myenergi data recovered")
    assert logged == [outage, recovered, outage, recovered]


async def test_unload_during_outage(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The integration can be removed while the cloud is down."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
    ):
        await _next_update(hass, init_integration)
        assert await hass.config_entries.async_unload(init_integration.entry_id)
        await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED
