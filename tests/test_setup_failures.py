"""Test setup when the cloud fails during the first update.

If the first update fails, Home Assistant must keep the entry in "retrying"
and try again later, without any entity being created. When the cloud works
again the entry loads.

Failures before the first update (the app login and the location lookup, #812)
and a refused login are not covered: today they are not retried (#812) or do
not start a re-login. They are fixed in their own threads, which add their
tests together with the fix.
"""

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from . import load_fixture_json

pytestmark = pytest.mark.parametrize("site", ["sites/two_of_each"])


def _entities(hass: HomeAssistant, entry: ConfigEntry) -> list[er.RegistryEntry]:
    """Return the entities registered for the config entry."""
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@pytest.mark.parametrize(
    "first_refresh",
    [
        pytest.param({"side_effect": TimeoutException()}, id="timeout"),
        pytest.param({"side_effect": MyenergiException(503)}, id="server-error"),
        pytest.param(
            {
                "return_value": {
                    "devices": {"status": -14},
                    "keys": load_fixture_json("sites/two_of_each")["keys"],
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

    # The cloud works again. Reloading runs the same setup that a retry does.
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _entities(hass, mock_config_entry)
