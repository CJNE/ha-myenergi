"""Test what happens when the myenergi cloud refuses the login.

pymyenergi raises WrongCredentials for a refused login, but also for any
reply without the myenergi server header, such as an error page during an
outage. So today a refused login is treated like any other failure: setup is
retried and a failed poll makes the entities unavailable until the cloud
answers again.

The config flow has a re-login step (reauth), but nothing starts it yet. The
step of the reauth plan that raises the error to start it (B4, after the
pymyenergi fix that tells the two cases apart) changes these tests.
"""

from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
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


def _reauth_flows(hass: HomeAssistant) -> list:
    """Return the re-login prompts Home Assistant shows for myenergi."""
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_login_refused_at_setup(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
) -> None:
    """A refused login during setup is retried and does not ask for a re-login."""
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data", side_effect=WrongCredentials
    ):
        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert _reauth_flows(hass) == []


async def test_login_refused_while_polling(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A refused login during polling is a failed update, logged once.

    The entry stays loaded, no re-login is asked for, and the entities come
    back once the cloud accepts the login again.
    """
    before = states(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data", side_effect=WrongCredentials
    ):
        for _ in range(3):
            await next_update(hass, init_integration)

    assert init_integration.state is ConfigEntryState.LOADED
    assert _reauth_flows(hass) == []
    assert set(states(hass, init_integration).values()) == {STATE_UNAVAILABLE}
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert problems[0].getMessage().endswith("myenergi update failed: WrongCredentials")

    await next_update(hass, init_integration)
    assert states(hass, init_integration) == before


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
