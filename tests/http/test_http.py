"""HTTP tests: the real pymyenergi against a fake myenergi cloud.

Only the HTTP replies are faked, so a pymyenergi release that breaks Home
Assistant is caught here. Nothing goes to the network.

Each test checks what a user sees: the config entry, the Zappi's "Last seen"
sensor (or its charge mode select), the error and the log. The replies are the
files in the scenario folders (see README.md); most tests send the replies of
read/ and swap one.
"""

import logging

import httpx
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi.const import CONF_USERNAME

from . import HERE
from . import LAST_SEEN
from . import LAST_SEEN_A_MINUTE_LATER
from . import ZAPPI
from . import body
from . import charge_mode
from . import error_reply
from . import last_seen
from . import logged_in_requests
from . import login_then
from . import next_update
from . import problems
from . import select_eco
from . import set_up_cloud

# read


async def test_read(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """The captured replies set up the integration, and a second poll reuses the server."""
    # Set up the integration.
    await set_up_cloud(hass, mock_config_entry)

    # The entry loads, the sensor shows the time in the captured status, and
    # nothing wrong is logged.
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert last_seen(hass, mock_config_entry) == LAST_SEEN
    assert problems(caplog) == []

    # The integration asked the director which server to use, then that server
    # for the keys, the status and the history.
    paths = [request.url.path for request in logged_in_requests(cloud)]
    assert paths[:3] == ["/cgi-jstatus-E", "/cgi-get-app-key-", "/cgi-jstatus-*"]
    assert paths[3].startswith(f"/cgi-jdayhour-Z{ZAPPI}-")
    assert len(paths) == 4

    # Every request logged in with the user name of the config entry.
    user = mock_config_entry.data[CONF_USERNAME]
    logins = [request.headers["Authorization"] for request in logged_in_requests(cloud)]
    assert all(f'username="{user}"' in login for login in logins)

    # The next poll asks the server for the status again, not the director.
    await next_update(hass, mock_config_entry)
    paths = [request.url.path for request in logged_in_requests(cloud)]
    assert paths.count("/cgi-jstatus-E") == 1
    assert paths.count("/cgi-jstatus-*") == 2


# write


async def test_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command the cloud accepts changes the charge mode."""
    # The captured Zappi charges in Fast mode.
    assert charge_mode(hass, cloud_integration) == "Fast"

    # Pick Eco. The integration sends the command and the cloud accepts it.
    await select_eco(hass, cloud_integration)

    assert cloud["command"].call_count == 1
    assert charge_mode(hass, cloud_integration) == "Eco"
    assert problems(caplog) == []


# rejected_write


async def test_rejected_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command the cloud refuses shows the user an error and keeps the old mode."""
    # The cloud refuses the command.
    cloud["command"].mock(side_effect=login_then(body("rejected_write/command.txt")))

    with pytest.raises(HomeAssistantError) as error:
        await select_eco(hass, cloud_integration)

    assert "COMMAND_REFUSED_-12" in str(error.value)
    assert charge_mode(hass, cloud_integration) == "Fast"
    assert problems(caplog) == []


# failed_write


async def test_failed_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command that fails on the server shows the user an error and keeps the old mode."""
    # The server answers the command with 503, "service unavailable".
    cloud["command"].mock(**error_reply(503))

    with pytest.raises(HomeAssistantError) as error:
        await select_eco(hass, cloud_integration)

    # The user sees the cause, the entry keeps working and the mode is the old one.
    assert "SERVICE_MAINTENANCE" in str(error.value)
    assert cloud_integration.state is ConfigEntryState.LOADED
    assert charge_mode(hass, cloud_integration) == "Fast"
    assert [
        record for record in caplog.records if record.exc_info
    ] == []  # no traceback


# no_devices


async def test_no_devices(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """An account without devices loads with the hub's entities only."""
    # The status lists no devices.
    status = (HERE / "no_devices" / "status.json").read_text()
    cloud["status"].mock(side_effect=login_then(status))

    await set_up_cloud(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )
    assert entries
    assert all("-hub-" in entry.unique_id for entry in entries)
    assert problems(caplog) == []


# Outages: unexpected_reply and server_unavailable


async def _assert_outage_and_recovery(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    entry: ConfigEntry,
    failing: dict,
    cause: str | None,
) -> None:
    """Make the status fail for three polls, then recover."""
    # The status fails for three polls.
    cloud["status"].mock(**failing)
    for _ in range(3):
        await next_update(hass, entry)

    # The entry stays loaded and the sensor unavailable. One line is logged, with
    # the cause and no traceback, however many polls fail.
    assert entry.state is ConfigEntryState.LOADED
    assert last_seen(hass, entry) == STATE_UNAVAILABLE
    logged = problems(caplog)
    assert len(logged) == 1
    assert logged[0].exc_info is None
    if cause:
        assert logged[0].getMessage().endswith(f"myenergi update failed: {cause}")

    # The cloud answers again, with a status from a minute later.
    later = body("read/status.txt").replace("19:37:58", "19:38:58")
    cloud["status"].mock(side_effect=login_then(later))
    await next_update(hass, entry)

    # The sensor shows the new time and the log says the integration recovered.
    assert last_seen(hass, entry) == LAST_SEEN_A_MINUTE_LATER
    assert any(
        "recovered" in r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO
    )


# unexpected_reply

UNEXPECTED_REPLIES = [
    pytest.param(error_reply(404), "NOT_FOUND", id="404"),
    pytest.param(
        {
            "side_effect": login_then(
                (HERE / "unexpected_reply/error_object.json").read_text()
            )
        },
        None,  # the wording for a 200 with an unexpected body is unclear (#806)
        id="error-object",
    ),
    pytest.param(
        {
            "side_effect": login_then(
                (HERE / "unexpected_reply/maintenance.html").read_text()
            )
        },
        None,
        id="html-page",
    ),
]


@pytest.mark.parametrize(("failing", "cause"), UNEXPECTED_REPLIES)
async def test_unexpected_reply(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    failing: dict,
    cause: str | None,
) -> None:
    """A reply that is not the status of the devices is an outage, not a crash."""
    await _assert_outage_and_recovery(
        hass, caplog, cloud, cloud_integration, failing, cause
    )


# server_unavailable

NO_DNS = "[Errno -3] Temporary failure in name resolution"

# (reply, the cause Home Assistant shows). One case per kind of failure; the
# causes for the other status codes are tested in pymyenergi.
UNAVAILABLE_REPLIES = [
    # Too many requests
    pytest.param(error_reply(429), "TOO_MANY_REQUESTS", id="429"),
    pytest.param(error_reply(503), "SERVICE_MAINTENANCE", id="503"),
    # A reply without the header that names the server, such as the error page
    # of a proxy
    pytest.param(
        error_reply(503, server=None), "SERVICE_MAINTENANCE", id="503-no-server"
    ),
    pytest.param({"side_effect": httpx.ReadTimeout}, "TimeoutException", id="timeout"),
    pytest.param(
        {"side_effect": httpx.ConnectError(NO_DNS)},
        "CONNECTION_ERROR",
        id="no-connection",
    ),
]


@pytest.mark.parametrize(("failing", "cause"), UNAVAILABLE_REPLIES)
async def test_server_unavailable_at_setup(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
    failing: dict,
    cause: str,
) -> None:
    """A failed reply at setup is retried later, and Home Assistant shows the cause."""
    cloud["status"].mock(**failing)

    await set_up_cloud(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.reason == f"myenergi update failed: {cause}"


@pytest.mark.parametrize(("failing", "cause"), UNAVAILABLE_REPLIES)
async def test_server_unavailable_while_polling(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    failing: dict,
    cause: str,
) -> None:
    """A failed poll makes the entity unavailable until the cloud answers again."""
    await _assert_outage_and_recovery(
        hass, caplog, cloud, cloud_integration, failing, cause
    )


async def test_server_unavailable_asks_the_director_again(
    hass: HomeAssistant, cloud: respx.MockRouter, cloud_integration: ConfigEntry
) -> None:
    """After a server error, the next poll asks the director again and follows it.

    myenergi moves accounts between servers. The integration recovers on the
    new server without a restart.
    """
    # The server fails once.
    cloud["status"].mock(**error_reply(503))
    await next_update(hass, cloud_integration)
    assert last_seen(hass, cloud_integration) == STATE_UNAVAILABLE

    # The director now names another server, and the cloud answers again.
    cloud["director"].mock(
        side_effect=login_then(body("read/director.txt"), server="s19.myenergi.net")
    )
    cloud["status"].mock(side_effect=login_then(body("read/status.txt")))
    await next_update(hass, cloud_integration)

    # The poll went to the new server.
    assert cloud["status"].calls.last.request.url.host == "s19.myenergi.net"
    assert last_seen(hass, cloud_integration) == LAST_SEEN
