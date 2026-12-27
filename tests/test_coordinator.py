"""Test polling the myenergi cloud: outages, unexpected replies and missing devices.

An outage may not raise an exception from an entity or log a traceback.
Entities go unavailable while there is no data and come back on their own
once the cloud answers again.

Sometimes the myenergi cloud answers with a success status but a body
pymyenergi does not expect, such as an error object instead of the list of
devices (#806). The integration must treat that like any other failed update:
entities go unavailable, one line is logged without a traceback, and
everything returns when a normal reply arrives. The wording of that message is
not checked: it is unclear today (#806) and is fixed in its own thread.

The cloud can leave a device out of a single reply. That causes no errors, and
the device is back with the next reply. Whether its entities should show their
last values or become unavailable meanwhile is a product decision for a
separate thread, so their states are not checked.
"""

import copy
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from botocore.exceptions import EndpointConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.coordinator import TARIFF_SCAN_INTERVAL

from . import async_fire_time_changed
from . import create_mock_myenergi_config_entry
from . import get_entity_id
from . import load_diagnostics
from . import logged_problems
from . import next_poll
from . import poll_changed_site
from . import serials_with_entities
from . import set_up_with_app_login
from . import states
from . import states_from_cloud
from . import tariff_state
from . import without_devices
from .account_api import AccountApi
from .const import MOCK_APP_CONFIG
from .const import MOCK_CONFIG
from .hub_api import HubApi
from .hub_api import fake_hub

ERROR_REPLY = {"status": -14, "statustext": "Service unavailable"}


def _assert_unavailable(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Check that only "Cloud connection" is available, and that it is off."""
    shown = states(hass, entry)
    cloud = f"{entry.entry_id}-hub-{MOCK_CONFIG[CONF_USERNAME]}-cloud_connection"
    assert shown.pop(get_entity_id(hass, "binary_sensor", cloud)) == STATE_OFF
    assert set(shown.values()) == {STATE_UNAVAILABLE}


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutException(), "TimeoutException"),
        (MyenergiException(503), "SERVICE_MAINTENANCE"),
        (WrongAppCredentials(), "WrongAppCredentials"),
    ],
    ids=["timeout", "server-error", "refused-app-login"],
)
async def test_cloud_unavailable(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    error: Exception,
    reason: str,
) -> None:
    """During an outage entities are unavailable and it is logged once.

    The log line names the cause and has no traceback, and repeated failed
    polls add no new lines (quality scale rule log-when-unavailable).
    pymyenergi raises its exceptions without a message, so the cause comes
    from the exception's type or HTTP status text.

    A refused app login is treated the same: it says nothing about the API key,
    so no re-login form is opened.
    """
    with patch("pymyenergi.connection.Connection.get", side_effect=error):
        for _ in range(3):
            await next_poll(hass, freezer)

    _assert_unavailable(hass, init_integration)
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    assert problems[0].getMessage().endswith(f"myenergi update failed: {reason}")
    assert init_integration.state is ConfigEntryState.LOADED
    assert hass.config_entries.flow.async_progress() == []


async def test_a_mistake_in_the_code_is_logged_with_its_location(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
) -> None:
    """Only a myenergi error is an outage; any other error needs a traceback to fix.

    Entities are unavailable all the same, and the next poll tries again.
    """
    before = states_from_cloud(hass, init_integration)
    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=KeyError("sno")):
        await next_poll(hass, freezer)

    _assert_unavailable(hass, init_integration)
    problems = logged_problems(caplog)
    assert [problem.exc_info[0] for problem in problems] == [KeyError]

    await next_poll(hass, freezer)

    assert states_from_cloud(hass, init_integration) == before


async def test_a_mistake_in_the_tariff_code_is_logged_with_its_location(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """It stops the tariff until the next read, and leaves the devices alone."""
    await set_up_with_app_login(hass)
    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    with patch("pymyenergi.hub.Hub.account_hubs", side_effect=KeyError("hubs")):
        await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_supplier").state == STATE_UNAVAILABLE
    assert hass.states.get(status).state != STATE_UNAVAILABLE
    # Once or twice: a read for the new half hour can come on top of the hourly one
    problems = logged_problems(caplog)
    assert {problem.exc_info[0] for problem in problems} == {KeyError}

    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_supplier").state != STATE_UNAVAILABLE


async def test_refused_api_key_while_running_asks_for_a_new_one(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """A refused API key makes entities unavailable and opens the re-login form."""
    with patch("pymyenergi.connection.Connection.get", side_effect=WrongCredentials):
        await next_poll(hass, freezer)

    _assert_unavailable(hass, init_integration)
    flows = hass.config_entries.flow.async_progress()
    assert [flow["step_id"] for flow in flows] == ["reauth_confirm"]


async def test_entities_recover_after_outage(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """Once the cloud answers again, entities show their values again."""
    before = states_from_cloud(hass, init_integration)
    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException):
        await next_poll(hass, freezer)

    await next_poll(hass, freezer)

    assert states_from_cloud(hass, init_integration) == before
    assert STATE_UNAVAILABLE not in before.values()


async def test_second_outage_is_logged_again(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
) -> None:
    """Each outage is logged once, and so is each recovery.

    After the cloud recovers, a later outage logs a new line, so the log shows
    every outage and when it ended.
    """
    for _ in range(2):
        with patch(
            "pymyenergi.connection.Connection.get", side_effect=TimeoutException
        ):
            await next_poll(hass, freezer)
            await next_poll(hass, freezer)
        await next_poll(hass, freezer)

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
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """The integration can be removed while the cloud is down."""
    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException):
        await next_poll(hass, freezer)
        assert await hass.config_entries.async_unload(init_integration.entry_id)
        await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED


async def test_app_token_refresh_fails_while_polling(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """A token that cannot be renewed stops the tariff, not the devices."""
    await set_up_with_app_login(hass)
    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    before = hass.states.get(status).state

    account_api.cognito.check_token.side_effect = EndpointConnectionError(
        endpoint_url="cognito"
    )
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert hass.states.get(status).state == before
    assert tariff_state(hass, "energy_supplier").state == STATE_UNAVAILABLE
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert (
        problems[0]
        .getMessage()
        .endswith('APP_LOGIN_ERROR: Could not connect to the endpoint URL: "cognito"')
    )

    account_api.cognito.check_token.side_effect = None
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_supplier").state == "British Gas"


async def test_a_poll_does_not_wait_for_the_app_server(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """The devices come from the hub, so a slow app server cannot freeze them.

    pymyenergi can read an export margin from the app server in each poll.
    Home Assistant does not show it, so it must not be asked for.
    """
    with patch("pymyenergi.connection.Connection.trpc_get", return_value={}) as read:
        await set_up_with_app_login(hass)
        await next_poll(hass, freezer, timedelta(minutes=5))

    read.assert_not_awaited()


def _refuse_app_login(account_api: AccountApi) -> None:
    """Make AWS Cognito refuse the app password, at sign in and at renewal."""
    refused = ClientError({"Error": {"Code": "NotAuthorizedException"}}, "Auth")
    account_api.cognito.authenticate.side_effect = refused
    account_api.cognito.check_token.side_effect = refused


async def test_refused_app_password_while_running_asks_for_a_new_one(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Only the app login is asked for, the devices go on, and the tariff returns."""
    entry = await set_up_with_app_login(hass)
    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    before = hass.states.get(status).state

    _refuse_app_login(account_api)
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    [flow] = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_app"
    assert hass.states.get(status).state == before

    new_login = {CONF_APP_EMAIL: "me@example.com", CONF_APP_PASSWORD: "new"}
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], new_login)

    assert result["errors"] == {"base": "app_auth"}

    account_api.cognito.authenticate.side_effect = None
    account_api.cognito.check_token.side_effect = None
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], new_login)
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_APP_PASSWORD] == "new"
    assert tariff_state(hass, "energy_supplier").state == "British Gas"


async def test_app_login_can_be_removed_when_it_is_refused(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Clearing both fields keeps the devices and drops the app login."""
    _refuse_app_login(account_api)
    entry = await set_up_with_app_login(hass)

    [flow] = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_app"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_APP_EMAIL] == ""
    assert entry.data[CONF_APP_PASSWORD] == ""
    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    assert hass.states.get(status).state != STATE_UNAVAILABLE


def _asked_logins(hass: HomeAssistant) -> list[str]:
    """The login forms Home Assistant is showing to the user."""
    return [flow["step_id"] for flow in hass.config_entries.flow.async_progress()]


async def test_refused_api_key_is_asked_for_when_the_app_login_is_refused_too(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """The devices need the API key, so it is asked for before the app password."""
    _refuse_app_login(account_api)
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)

    with patch("pymyenergi.connection.Connection.get", side_effect=WrongCredentials()):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert _asked_logins(hass) == ["reauth_confirm"]


async def test_api_key_refused_later_replaces_the_app_password_question(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """A pending app password form does not hide that the devices stopped."""
    await set_up_with_app_login(hass)
    _refuse_app_login(account_api)
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)
    assert _asked_logins(hass) == ["reauth_app"]

    with patch("pymyenergi.connection.Connection.get", side_effect=WrongCredentials()):
        await next_poll(hass, freezer)

    assert _asked_logins(hass) == ["reauth_confirm"]


@pytest.mark.parametrize(
    "outage",
    [
        pytest.param({"read_error": TimeoutException()}, id="timeout"),
        pytest.param({"read_error": MyenergiException(503)}, id="server-error"),
        pytest.param({"hubs": []}, id="no-hubs"),
    ],
)
async def test_account_tariff_unavailable_at_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    outage: dict,
) -> None:
    """Tariff sensors wait for the account API, and the devices are set up anyway.

    Failing to read the account tariff must not stop the devices. The tariff
    sensors are unavailable until the account API answers, which is tried again
    with the next hourly poll.
    """
    for name, value in outage.items():
        setattr(account_api, name, value)

    entry = await set_up_with_app_login(hass)

    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    assert hass.states.get(status).state != STATE_UNAVAILABLE
    assert tariff_state(hass, "energy_supplier").state == STATE_UNAVAILABLE

    account_api.read_error = None
    account_api.hubs = [account_api.hub]
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert entry.state is ConfigEntryState.LOADED
    assert tariff_state(hass, "energy_supplier").state == "British Gas"


async def test_account_error_reply_is_not_read_as_no_schedule(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """An error object from the account API makes the tariff unavailable."""
    account_api.error_reply_for = "/GetDualTariffEnergyPrices"

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "energy_supplier").state == STATE_UNAVAILABLE


async def test_account_tariff_is_read_for_an_own_location(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """An owner has no invitation id, and sending an empty one fails the read."""
    await set_up_with_app_login(hass)

    assert tariff_state(hass, "energy_supplier").state == "British Gas"
    assert tariff_state(hass, "energy_tariff").state == "Standard Variable"


async def test_account_tariff_outage_while_polling_is_logged_once(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """A failed hourly tariff poll shows unavailable sensors and one log line.

    The device sensors keep working, and the tariff sensors come back when the
    account API answers again.
    """
    await set_up_with_app_login(hass)
    status = get_entity_id(hass, "sensor", "77889900ab-10000021-status")

    account_api.read_error = TimeoutException()
    for _ in range(2):
        await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_tariff").state == STATE_UNAVAILABLE
    assert hass.states.get(status).state != STATE_UNAVAILABLE
    problems = [
        record
        for record in logged_problems(caplog)
        if "myenergi_tariff" in record.getMessage()
    ]
    assert len(problems) == 1
    assert problems[0].exc_info is None

    account_api.read_error = None
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_tariff").state == "Standard Variable"


def _reply_with_devices(devices) -> dict:
    """Return the recorded site with another device list."""
    reply = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    reply["devices"] = devices
    return reply


@pytest.mark.parametrize(
    "devices",
    [
        pytest.param(ERROR_REPLY, id="error-object"),
        pytest.param("Service unavailable", id="text"),
        pytest.param(None, id="empty"),
    ],
)
async def test_unexpected_device_list(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    devices,
) -> None:
    """A reply that is not a list of devices is one failed update, logged once."""
    before = states_from_cloud(hass, init_integration)

    with fake_hub(_reply_with_devices(devices)):
        for _ in range(3):
            await next_poll(hass, freezer)

    _assert_unavailable(hass, init_integration)
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    assert problems[0].getMessage().startswith("Error fetching myenergi data")

    await next_poll(hass, freezer)
    assert states_from_cloud(hass, init_integration) == before


async def test_unexpected_history_reply(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
) -> None:
    """A history reply without the device's rows (#806) keeps the live data.

    The "today" totals keep their last value, with one warning however often
    the read fails.
    """
    before = states_from_cloud(hass, init_integration)

    mock_myenergi.history["Z"] = None
    # History is read again five minutes after setup, and fails twice
    await next_poll(hass, freezer, timedelta(minutes=5))
    await next_poll(hass, freezer, timedelta(minutes=5))

    assert states_from_cloud(hass, init_integration) == before
    problems = logged_problems(caplog)
    assert len(problems) == 1
    assert problems[0].levelno == logging.WARNING


async def test_refused_api_key_during_a_history_read(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """A refused API key asks the user for it, also when only history saw it."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history",
        side_effect=WrongCredentials(),
    ):
        await next_poll(hass, freezer, timedelta(minutes=5))

    assert [
        flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()
    ] == ["reauth"]


async def test_device_missing_from_one_poll(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
) -> None:
    """Both Eddis missing from one reply cause no errors, and they are back after.

    The entities of the missing devices stay registered, and the next poll that
    has them again works as before.
    """
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    before = serials_with_entities(hass, init_integration)

    await poll_changed_site(hass, freezer, without_devices(full_site, "eddi"))
    assert serials_with_entities(hass, init_integration) == before

    await poll_changed_site(hass, freezer, full_site)
    assert serials_with_entities(hass, init_integration) == before
    assert logged_problems(caplog) == []


async def test_device_gone_from_the_reply_is_unavailable_after_five_minutes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
) -> None:
    """A short gap is bridged; after five minutes old values are not shown.

    "Last seen" stays readable, to show when the device was last heard from.
    """
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    without_eddi = without_devices(full_site, "eddi")
    eddi_mode = get_entity_id(hass, "select", "77889900ab-10000001-operating_mode")
    last_seen = get_entity_id(
        hass, "sensor", "77889900ab-10000001-device_data_timestamp"
    )
    zappi = get_entity_id(hass, "sensor", "77889900ab-10000021-status")
    mode_before = hass.states.get(eddi_mode).state
    seen_before = hass.states.get(last_seen).state

    await poll_changed_site(hass, freezer, without_eddi)
    with fake_hub(without_eddi):
        await next_poll(hass, freezer, timedelta(minutes=4))
        assert hass.states.get(eddi_mode).state == mode_before

        await next_poll(hass, freezer)
        assert hass.states.get(eddi_mode).state == STATE_UNAVAILABLE
        assert hass.states.get(last_seen).state == seen_before
        assert hass.states.get(zappi).state != STATE_UNAVAILABLE

    await poll_changed_site(hass, freezer, full_site)
    assert hass.states.get(eddi_mode).state == mode_before


# A device in the recorded site is busy, which would read the totals every minute
NO_FAST_HISTORY = {"fast_history_when_busy": False}


async def _set_up_at(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, time: str
) -> None:
    """Set up the integration with the clock at this UTC time."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(f"{time}+00:00")
    entry = create_mock_myenergi_config_entry(hass, options=NO_FAST_HISTORY)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_history_is_read_every_five_minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """Polls in between use the history that was read before."""
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        await _set_up_at(hass, freezer, "2026-12-23 12:00:00")
        for _ in range(4):
            await next_poll(hass, freezer)
        assert history.await_count == 1

        await next_poll(hass, freezer)

    assert history.await_count == 2


async def test_history_is_read_at_once_on_a_new_day(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """The "today" counters start again with the first poll after midnight."""
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        await _set_up_at(hass, freezer, "2026-12-23 23:59:30")
        await next_poll(hass, freezer)

    assert history.await_count == 2
    assert history.await_args.args[0] == datetime(2026, 12, 24, tzinfo=UTC)


async def test_history_is_read_on_every_poll_before_midnight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """The last five minutes of a day are not lost from its "today" counters."""
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        await _set_up_at(hass, freezer, "2026-12-23 23:55:30")
        for _ in range(3):
            await next_poll(hass, freezer)

    assert history.await_count == 4


@pytest.mark.parametrize(
    ("start", "reads"),
    [
        pytest.param("2026-10-25 22:30:30", [24], id="25-hour-day"),
        pytest.param("2026-10-25 22:55:30", [24], id="25-hour-day-has-an-hour-left"),
        pytest.param("2026-10-25 23:10:30", [25], id="25-hour-day-last-hour"),
        pytest.param("2026-10-25 23:55:30", [25] * 4, id="25-hour-day-before-midnight"),
        pytest.param("2027-03-28 22:55:30", [24] * 4, id="23-hour-day-before-midnight"),
    ],
)
async def test_history_when_the_clock_changes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    start: str,
    reads: list[int],
) -> None:
    """A day of 23 or 25 hours is read to its end; `reads` are the hours asked for.

    In London 25 October 2026 ends at 00:00 UTC, 25 hours after it started, and
    28 March 2027 at 23:00 UTC, after 23 hours.
    """
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(f"{start}+00:00")
    entry = create_mock_myenergi_config_entry(hass, options=NO_FAST_HISTORY)
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(3):
            await next_poll(hass, freezer)

    assert [call.args[1] for call in history.await_args_list] == reads


async def test_failed_history_read_is_retried_after_five_minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """A failing history read is not repeated on every poll."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history",
        side_effect=[None, TimeoutException(), None],
    ) as history:
        await _set_up_at(hass, freezer, "2026-12-23 12:00:00")
        await next_poll(hass, freezer, timedelta(minutes=5))
        await next_poll(hass, freezer)
        assert history.await_count == 2

        await next_poll(hass, freezer, timedelta(minutes=4))

    assert history.await_count == 3


async def test_failed_history_read_is_not_repeated_on_every_poll_before_midnight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """The reads on every poll before midnight stop when a read fails."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history",
        side_effect=[None, TimeoutException(), None],
    ) as history:
        await _set_up_at(hass, freezer, "2026-12-23 23:55:30")
        for _ in range(4):
            await next_poll(hass, freezer)
        assert history.await_count == 2

        # The new day is read at once
        await next_poll(hass, freezer)

    assert history.await_count == 3
    assert history.await_args.args[0] == datetime(2026, 12, 24, tzinfo=UTC)


async def test_failed_first_history_read_retries_the_setup(
    hass: HomeAssistant, mock_myenergi: HubApi
) -> None:
    """Without any totals yet, setup waits instead of showing wrong ones."""
    entry = create_mock_myenergi_config_entry(hass)
    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history",
        side_effect=TimeoutException(),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize(
    ("options", "load", "minutes"),
    [
        pytest.param({}, 0, 5, id="default"),
        pytest.param({"history_interval": 1}, 0, 1, id="chosen-shortest"),
        pytest.param({"history_interval": 15}, 0, 15, id="chosen-longest"),
        pytest.param({}, 7000, 1, id="charging"),
        pytest.param({}, -2000, 1, id="discharging"),
        pytest.param({}, 60, 5, id="standby-is-not-busy"),
        pytest.param({"fast_history_when_busy": False}, 7000, 5, id="switched-off"),
    ],
)
async def test_history_interval(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    options: dict,
    load: int,
    minutes: int,
) -> None:
    """Totals are read at the chosen interval, and every minute while busy."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-12-23 12:00:00+00:00")
    entry = create_mock_myenergi_config_entry(hass, options=options)

    def clamps(device) -> None:
        device.ct_groups = {"ct_internal_load": load}

    with (
        patch("pymyenergi.client.MyenergiClient.refresh_history") as history,
        patch("pymyenergi.base_device.BaseDevice.refresh_ct_groups", clamps),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(minutes - 1):
            await next_poll(hass, freezer)
        assert history.await_count == 1

        await next_poll(hass, freezer)

    assert history.await_count == 2


async def test_history_read_counts_a_poll_that_is_just_early(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """Home Assistant may poll a fraction of a second early; that read is not skipped."""
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        await _set_up_at(hass, freezer, "2026-12-23 12:00:00")
        for _ in range(4):
            await next_poll(hass, freezer)
        freezer.tick(timedelta(seconds=55))
        async_fire_time_changed(hass, fire_all=True)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert history.await_count == 2


async def test_a_long_interval_does_not_widen_the_reads_before_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """Only the last 5 minutes of the day are read at every poll, as before."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-12-23 23:48:00+00:00")
    entry = create_mock_myenergi_config_entry(
        hass, options={**NO_FAST_HISTORY, "history_interval": 15}
    )
    with patch("pymyenergi.client.MyenergiClient.refresh_history") as history:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        history.reset_mock()

        await next_poll(hass, freezer)

    history.assert_not_called()


async def test_a_gone_device_does_not_keep_the_totals_busy(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The last reading of a device that dropped out is old, not charging."""
    freezer.move_to("2026-12-23 12:00:00+00:00")
    entry = create_mock_myenergi_config_entry(hass)

    def clamps(device) -> None:
        device.ct_groups = {"ct_internal_load": 7000}

    with (
        patch("pymyenergi.client.MyenergiClient.refresh_history") as history,
        patch("pymyenergi.base_device.BaseDevice.refresh_ct_groups", clamps),
        patch(
            "pymyenergi.base_device.BaseDevice.is_gone",
            new_callable=PropertyMock,
            return_value=True,
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        history.reset_mock()

        await next_poll(hass, freezer)

    history.assert_not_called()


@pytest.mark.parametrize(
    ("setup", "text"),
    [
        pytest.param(
            {"hubs": []}, "The myenergi account returned no hubs", id="no-hubs"
        ),
        pytest.param(
            {"refused": True}, "myenergi refused the app login", id="app-login"
        ),
    ],
)
async def test_failed_tariff_read_says_why(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    setup: dict,
    text: str,
) -> None:
    """The log names the problem in words, not as a translation key."""
    if setup.get("refused"):
        _refuse_app_login(account_api)
    else:
        account_api.hubs = setup["hubs"]

    await set_up_with_app_login(hass)

    assert any(p.getMessage().endswith(text) for p in logged_problems(caplog))


async def test_refused_api_key_says_why(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """The log names the refused API key and the reason."""
    with patch("pymyenergi.connection.Connection.get", side_effect=WrongCredentials()):
        await next_poll(hass, freezer)

    [problem] = logged_problems(caplog)
    assert problem.getMessage().endswith(
        "myenergi refused the API key: WrongCredentials"
    )


async def test_a_mistake_reading_the_totals_keeps_the_live_values(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """The totals are extra: no error in reading them takes the devices down."""
    before = states_from_cloud(hass, init_integration)
    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history", side_effect=KeyError("gep")
    ) as history:
        await next_poll(hass, freezer, timedelta(minutes=5))

    assert history.await_count == 1
    assert states_from_cloud(hass, init_integration) == before
    [problem] = logged_problems(caplog)
    assert problem.levelno == logging.WARNING


async def test_a_mistake_reading_one_day_of_prices_keeps_the_tariff(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """One day of prices is extra: no error in reading it takes the tariff down."""
    account_api.price_error = KeyError("valueWithVAT")

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "energy_supplier").state == "British Gas"
