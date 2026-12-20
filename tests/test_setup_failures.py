"""Test setup when the cloud fails during the first update.

If the first update fails, Home Assistant must keep the entry in "retrying"
and try again later, without any entity being created. When the cloud works
again the entry loads.

The same holds when the app login or the location lookup fails before the
first update (#812). A refused login does not start a re-login yet; it is
retried like any other failure. The re-login form exists, but nothing opens
it until the reauth plan's step B4, which changes the refused-login case.
"""

from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD

from . import create_mock_myenergi_config_entry
from . import load_diagnostics
from .const import MOCK_CONFIG

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


def _entities(hass: HomeAssistant, entry: ConfigEntry) -> list[er.RegistryEntry]:
    """Return the entities registered for the config entry."""
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@pytest.mark.parametrize(
    "first_refresh",
    [
        pytest.param({"side_effect": TimeoutException()}, id="timeout"),
        pytest.param({"side_effect": MyenergiException(503)}, id="server-error"),
        pytest.param({"side_effect": WrongCredentials()}, id="refused-login"),
        pytest.param(
            {
                "return_value": {
                    "devices": {"status": -14},
                    "keys": load_diagnostics("eddi2_harvi2_zappi2")["keys"],
                }
            },
            id="unexpected-reply",
        ),
    ],
)
async def test_first_update_fails_then_works(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
    first_refresh: dict,
) -> None:
    """A failed first update leaves the entry retrying, and a later try loads it."""
    with patch("pymyenergi.client.MyenergiClient.fetch_data", **first_refresh):
        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert _entities(hass, mock_config_entry) == []
    # No re-login form is opened, not even for a refused login.
    assert hass.config_entries.flow.async_progress() == []

    # The cloud works again. Reloading runs the same setup that a retry does.
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _entities(hass, mock_config_entry)


@pytest.mark.parametrize(
    ("app_login", "location_lookup"),
    [
        pytest.param(
            {"side_effect": EndpointConnectionError(endpoint_url="cognito")},
            {},
            id="app-login-no-internet",
        ),
        pytest.param({}, {"side_effect": TimeoutException()}, id="location-timeout"),
    ],
)
async def test_app_login_fails_then_works(
    hass: HomeAssistant, mock_myenergi: None, app_login: dict, location_lookup: dict
) -> None:
    """A failed app login or location lookup is retried, and a later try loads (#812)."""
    entry = create_mock_myenergi_config_entry(
        hass,
        data={**MOCK_CONFIG, CONF_APP_EMAIL: "me@example.com", CONF_APP_PASSWORD: "pw"},
    )
    with (
        patch("pymyenergi.connection.Cognito", **app_login),
        patch("pymyenergi.connection.Connection.discoverLocations", **location_lookup),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _entities(hass, entry) == []

    # The internet is back. Reloading runs the same setup that a retry does.
    with (
        patch("pymyenergi.connection.Cognito"),
        patch("pymyenergi.connection.Connection.discoverLocations"),
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _entities(hass, entry)
