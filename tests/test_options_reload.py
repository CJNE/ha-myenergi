"""Test what happens when the user saves the integration's options.

Saving the options reloads the integration. The entities stay the same, the
new update interval and app login are used from then on, and saving while the
cloud is down does not leave the integration stuck.
"""

from datetime import timedelta
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_SCAN_INTERVAL

from . import create_mock_myenergi_config_entry
from . import load_diagnostics
from . import states
from .const import MOCK_CONFIG
from .test_missing_values import unique_ids

try:
    from pytest_homeassistant.common import async_fire_time_changed
except ImportError:
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


async def _save_options(hass: HomeAssistant, entry: ConfigEntry, **user_input) -> None:
    """Open the options form, submit it, and wait for the reload to finish."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=user_input
    )
    await hass.async_block_till_done()


async def _polls_after(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fetch, seconds: int
) -> int:
    """Let time pass and return how many times the cloud was asked since."""
    calls = fetch.call_count
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    # A scheduled poll runs as a background task.
    await hass.async_block_till_done(wait_background_tasks=True)
    return fetch.call_count - calls


async def test_new_update_interval_after_saving_options(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """Saving a new interval reloads the entry, keeps its entities and polls at that pace."""
    before = unique_ids(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data",
        return_value=load_diagnostics("eddi2_harvi2_zappi2"),
    ) as fetch:
        await _save_options(hass, init_integration, **{CONF_SCAN_INTERVAL: 300})

        assert init_integration.state is ConfigEntryState.LOADED
        assert unique_ids(hass, init_integration) == before
        assert STATE_UNAVAILABLE not in states(hass, init_integration).values()

        # The default interval is 60 seconds; the new one is 300.
        assert await _polls_after(hass, freezer, fetch, 200) == 0
        assert await _polls_after(hass, freezer, fetch, 110) == 1


async def test_update_interval_from_older_installs(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: None
) -> None:
    """An interval stored with the login data, as older releases did, is still used."""
    entry = create_mock_myenergi_config_entry(
        hass, data={**MOCK_CONFIG, CONF_SCAN_INTERVAL: 120}
    )
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data",
        return_value=load_diagnostics("eddi2_harvi2_zappi2"),
    ) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # The default interval is 60 seconds; this one is 120.
        assert await _polls_after(hass, freezer, fetch, 100) == 0
        assert await _polls_after(hass, freezer, fetch, 30) == 1


async def test_new_app_login_used_after_saving_options(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """An app login typed in the options is used to log in when the entry reloads."""
    with (
        patch("pymyenergi.connection.Cognito") as cognito,
        patch(
            "pymyenergi.connection.Connection.discoverLocations", AsyncMock()
        ) as discover,
        # The account tariff is read over the app login too; keep it offline.
        patch(
            "pymyenergi.connection.Connection.get",
            AsyncMock(side_effect=TimeoutException),
        ),
    ):
        await _save_options(
            hass,
            init_integration,
            **{
                CONF_SCAN_INTERVAL: 60,
                CONF_APP_EMAIL: "me@example.com",
                CONF_APP_PASSWORD: "pw",
            },
        )

    assert init_integration.state is ConfigEntryState.LOADED
    assert cognito.call_args.kwargs["username"] == "me@example.com"
    cognito.return_value.authenticate.assert_called_with(password="pw")
    discover.assert_awaited()


async def test_saving_options_while_cloud_is_down(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Saving options during an outage leaves the entry retrying, and it loads later."""
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data", side_effect=TimeoutException
    ):
        await _save_options(hass, init_integration, **{CONF_SCAN_INTERVAL: 120})

    assert init_integration.state is ConfigEntryState.SETUP_RETRY
    assert init_integration.options == {CONF_SCAN_INTERVAL: 120}

    # The cloud works again. Reloading runs the same setup that a retry does.
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.LOADED
