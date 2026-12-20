"""Test setting up, reloading and unloading the myenergi integration.

Setup creates entities for the devices the cloud reports, and only those. A
device added later gets its entities after a reload, because entities are
created at setup. Until then the poll keeps working, logs nothing and
duplicates nothing.

If the first update fails, Home Assistant keeps the entry in "retrying",
creates no entity, and tries again later. When the cloud works again the entry
loads. The same holds when the app login or the location lookup fails before
the first update (#812). A refused login does not start a re-login yet; it is
retried like any other failure. The re-login form exists, but nothing opens it
until the reauth plan's step B4, which changes the refused-login case.

Saving the options reloads the integration. The entities stay the same, the
new update interval and app login are used from then on, and saving while the
cloud is down does not leave the integration stuck.

test_reload_delegates_to_config_entries_manager is a regression test for the
options-update reload path. Previously the reload listener was registered
without tracking its unsub handle (leaking a fresh listener on every setup) and
reload was hand-rolled as unload+setup, which could race and strand the
coordinator without a running refresh loop. The fix registers the listener via
async_on_unload and delegates reload to the config-entries manager.
"""

from datetime import timedelta
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi import MyenergiDataUpdateCoordinator
from custom_components.myenergi import async_reload_entry
from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_SCAN_INTERVAL
from custom_components.myenergi.const import DOMAIN

from . import MockConfigEntry
from . import async_fire_time_changed
from . import create_mock_myenergi_config_entry
from . import load_diagnostics
from . import logged_problems
from . import poll_changed_site
from . import serials_with_entities
from . import set_up
from . import states
from . import without_devices
from .const import MOCK_CONFIG

SITE = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


ALL_DEVICES = {
    "eddi": {"10000001", "10000002"},
    "harvi": {"10000011", "10000111"},
    "zappi": {"10000021", "10000321"},
}
EDDIS = ALL_DEVICES["eddi"]


# We can pass fixtures as defined in conftest.py to tell pytest to use the fixture
# for a given test. We can also leverage fixtures and mocks that are available in
# Home Assistant using the pytest-homeassistant plugin.
# Setup, reload and unload are driven through the config entries manager so the
# entry transitions through the states (SETUP_IN_PROGRESS -> LOADED) that
# DataUpdateCoordinator.async_config_entry_first_refresh now requires.
async def test_setup_unload_and_reload_entry(hass, mock_myenergi):
    """Test entry setup, reload and unload."""
    config_entry = create_mock_myenergi_config_entry(hass)

    # Set up the entry and assert that the coordinator is stored where we expect.
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert isinstance(
        hass.data[DOMAIN][config_entry.entry_id], MyenergiDataUpdateCoordinator
    )

    # Reload the entry and assert the coordinator is rebuilt and still present.
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert isinstance(
        hass.data[DOMAIN][config_entry.entry_id], MyenergiDataUpdateCoordinator
    )

    # Unload the entry and verify that the data has been removed.
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert config_entry.entry_id not in hass.data[DOMAIN]


async def test_setup_entry_exception(hass, error_on_get_data):
    """Test the entry retries setup when the API raises during first refresh."""
    config_entry = create_mock_myenergi_config_entry(hass)

    # The `error_on_get_data` fixture makes the first refresh fail, which surfaces
    # as ConfigEntryNotReady and leaves the entry in the SETUP_RETRY state.
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize(
    "kept",
    [
        pytest.param(("zappi",), id="only-zappi"),
        pytest.param(("eddi",), id="only-eddi"),
        pytest.param(("harvi",), id="only-harvi"),
        pytest.param((), id="hub-only"),
    ],
)
async def test_site_with_only_some_device_types(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    kept: tuple[str, ...],
) -> None:
    """A site that has only some device types gets entities for those only."""
    data = without_devices(
        load_diagnostics("eddi2_harvi2_zappi2"),
        *(kind for kind in ALL_DEVICES if kind not in kept),
    )

    await set_up(hass, mock_config_entry, data)

    expected = {"hub"}.union(*(ALL_DEVICES[kind] for kind in kept))
    assert serials_with_entities(hass, mock_config_entry) == expected
    assert logged_problems(caplog) == []


def _entities(hass: HomeAssistant, entry: ConfigEntry) -> list[er.RegistryEntry]:
    """Return the entities registered for the config entry."""
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@SITE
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


@SITE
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


async def test_reload_delegates_to_config_entries_manager(hass):
    """async_reload_entry delegates to hass.config_entries.async_reload.

    The manager serialises unload/setup and rebuilds the coordinator (and its
    refresh scheduler) cleanly. The integration must not hand-roll the cycle as
    unload+setup, which could race on an options update and strand the
    coordinator without a running poll loop.
    """
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with patch.object(
        hass.config_entries, "async_reload", new=AsyncMock()
    ) as mock_reload:
        await async_reload_entry(hass, config_entry)

    mock_reload.assert_awaited_once_with(config_entry.entry_id)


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


@SITE
async def test_new_update_interval_after_saving_options(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """Saving a new interval reloads the entry, keeps its entities and polls at that pace."""
    before = states(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data",
        return_value=load_diagnostics("eddi2_harvi2_zappi2"),
    ) as fetch:
        await _save_options(hass, init_integration, **{CONF_SCAN_INTERVAL: 300})

        assert init_integration.state is ConfigEntryState.LOADED
        # The same entities, all with a value again.
        assert states(hass, init_integration).keys() == before.keys()
        assert STATE_UNAVAILABLE not in states(hass, init_integration).values()

        # The default interval is 60 seconds; the new one is 300.
        assert await _polls_after(hass, freezer, fetch, 200) == 0
        assert await _polls_after(hass, freezer, fetch, 110) == 1


@SITE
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


@SITE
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


@SITE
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


def _unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Return the unique_id of every entity of the config entry."""
    return [
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    ]


@SITE
async def test_device_added_after_setup(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """A device added after setup gets its entities after a reload, with no duplicates."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, without_devices(full_site, "eddi"))
    before = _unique_ids(hass, mock_config_entry)
    assert not EDDIS & serials_with_entities(hass, mock_config_entry)

    # The Eddis show up in the next reply.
    await poll_changed_site(hass, freezer, full_site)

    coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
    assert coordinator.last_update_success
    assert {d.serial_number for d in coordinator.client.get_devices_sync()} >= {
        10000001,
        10000002,
    }
    assert _unique_ids(hass, mock_config_entry) == before
    assert logged_problems(caplog) == []

    with patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=full_site):
        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    after = _unique_ids(hass, mock_config_entry)
    assert EDDIS <= serials_with_entities(hass, mock_config_entry)
    assert len(after) == len(set(after))
    assert set(before) < set(after)
