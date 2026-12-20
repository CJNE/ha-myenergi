"""Test what users see when the myenergi cloud is unavailable.

An outage may not raise an exception from an entity or log a traceback.
Entities go unavailable while there is no data and come back on their own
once the cloud answers again.
"""

import logging
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD

from . import create_mock_myenergi_config_entry
from . import logged_problems
from . import next_update
from . import states
from .const import MOCK_CONFIG

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutException(), "TimeoutException"),
        (MyenergiException(503), "SERVICE_MAINTENANCE"),
        (WrongCredentials(), "WrongCredentials"),
    ],
    ids=["timeout", "server-error", "refused-login"],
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

    A refused login is treated the same for now: the entry stays loaded and no
    re-login form is opened. The reauth plan's step B4 changes that case.
    """
    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=error):
        for _ in range(3):
            await next_update(hass, init_integration)

    assert set(states(hass, init_integration).values()) == {STATE_UNAVAILABLE}
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    assert problems[0].getMessage().endswith(f"myenergi update failed: {reason}")
    assert init_integration.state is ConfigEntryState.LOADED
    assert hass.config_entries.flow.async_progress() == []


async def test_entities_recover_after_outage(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Once the cloud answers again, entities show their values again."""
    before = states(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.refresh", side_effect=TimeoutException
    ):
        await next_update(hass, init_integration)

    await next_update(hass, init_integration)

    assert states(hass, init_integration) == before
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
            await next_update(hass, init_integration)
            await next_update(hass, init_integration)
        await next_update(hass, init_integration)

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
        await next_update(hass, init_integration)
        assert await hass.config_entries.async_unload(init_integration.entry_id)
        await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def test_app_token_refresh_fails_while_polling(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_myenergi: None,
) -> None:
    """When the app login token cannot be renewed, the poll fails and recovers.

    With an app login, every poll first renews the token at Amazon Cognito.
    If that fails (no internet), the entities go unavailable, the cause is
    logged once, and they come back when the token can be renewed again.
    """
    entry = create_mock_myenergi_config_entry(
        hass,
        data={**MOCK_CONFIG, CONF_APP_EMAIL: "me@example.com", CONF_APP_PASSWORD: "pw"},
    )
    cognito = MagicMock()
    with (
        patch("pymyenergi.connection.Cognito", return_value=cognito),
        patch("pymyenergi.connection.Connection.discoverLocations"),
        # The account tariff is read over the app login too; keep it offline.
        patch(
            "pymyenergi.connection.Connection.get",
            AsyncMock(side_effect=TimeoutException),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        before = states(hass, entry)

        cognito.check_token.side_effect = EndpointConnectionError(
            endpoint_url="cognito"
        )
        await next_update(hass, entry)

        assert set(states(hass, entry).values()) == {STATE_UNAVAILABLE}
        # The tariff has its own update, which fails too and is not counted.
        problems = [
            record
            for record in logged_problems(caplog)
            if "myenergi update failed" in record.getMessage()
        ]
        assert len(problems) == 1
        assert (
            problems[0]
            .getMessage()
            .endswith(
                'myenergi update failed: Could not connect to the endpoint URL: "cognito"'
            )
        )

        cognito.check_token.side_effect = None
        await next_update(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert states(hass, entry) == before
