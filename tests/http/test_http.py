"""HTTP tests: the real pymyenergi against a fake myenergi cloud.

Only the HTTP replies are faked, so a pymyenergi release that breaks Home
Assistant is caught here. Nothing goes to the network.

Each test checks what a user sees: the config entry, the Zappi's "Last update"
sensor (or its charge mode select), the error and the log. The replies are the
files in the scenario folders (see README.md); most tests send the replies of
read/ and swap one.
"""

import logging
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.select import SERVICE_SELECT_OPTION
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_OPTION
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN
from custom_components.myenergi.const import CONF_USERNAME

HERE = Path(__file__).parent
SERVER = "s99.myenergi.net"  # the server the captured director names
ZAPPI = "10000002"

# The captured status says the Zappi last reported at 19:37:58 UTC.
LAST_UPDATE = "2026-12-18T19:37:58+00:00"
LAST_UPDATE_A_MINUTE_LATER = "2026-12-18T19:38:58+00:00"


def _body(file: str) -> str:
    """Return the body of a captured reply: the text after the empty line."""
    return (HERE / file).read_text().split("\n\n", 1)[1].strip()


def _login_then(body: str, server: str | None = None) -> Callable:
    """Answer like myenergi: refuse the first request, answer once it has a login.

    httpx sends no login at first, gets a 401 and sends the request again with
    it. A server names itself in its replies, unless a server is given.
    """

    def answer(request: httpx.Request) -> httpx.Response:
        if "Authorization" not in request.headers:
            return httpx.Response(
                401,
                headers={
                    "WWW-Authenticate": 'Digest realm="MyEnergi Telemetry", nonce="n", qop="auth"',
                    "X_MYENERGI-asn": "undefined",
                },
            )
        headers = {"X_MYENERGI-asn": server or request.url.host}
        return httpx.Response(200, headers=headers, content=body)

    return answer


def _error(status: int, server: str | None = SERVER) -> dict:
    """Return the arguments to make a route answer with an error status.

    Without a server the reply lacks the header that names it, as the error
    page of a proxy does.
    """
    headers = {"X_MYENERGI-asn": server} if server else {}
    return {"return_value": httpx.Response(status, headers=headers)}


@pytest.fixture
def cloud() -> Iterator[respx.MockRouter]:
    """Fake the myenergi cloud with the captured replies of read/ and write/.

    The routes are named after what they answer. A test makes the cloud fail by
    changing one of them.
    """
    with respx.mock(assert_all_called=False) as router:
        router.get("https://director.myenergi.net/cgi-jstatus-E", name="director").mock(
            side_effect=_login_then(_body("read/director.txt"), server=SERVER)
        )
        # Any myenergi server answers; the director decides which one is used.
        server = {"host__regex": r"s\d+\.myenergi\.net"}
        router.get(path="/cgi-get-app-key-", name="keys", **server).mock(
            side_effect=_login_then(_body("read/keys.txt"))
        )
        router.get(path="/cgi-jstatus-*", name="status", **server).mock(
            side_effect=_login_then(_body("read/status.txt"))
        )
        # The history is asked for the current day, which is not fixed.
        router.get(
            path__startswith=f"/cgi-jdayhour-Z{ZAPPI}-", name="history", **server
        ).mock(side_effect=_login_then(_body("read/history.txt")))
        # The command to set the charge mode to 2, Eco.
        router.get(
            path=f"/cgi-zappi-mode-Z{ZAPPI}-2-0-0-0000", name="command", **server
        ).mock(side_effect=_login_then(_body("write/command.txt")))
        yield router


async def _set_up(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
async def cloud_integration(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> ConfigEntry:
    """Set up the integration against the fake cloud."""
    await _set_up(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    return mock_config_entry


def _requests(cloud: respx.MockRouter) -> list[httpx.Request]:
    """Return the requests the cloud got with a login, not the ones it refused."""
    return [c.request for c in cloud.calls if "Authorization" in c.request.headers]


async def _next_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run the next poll of the myenergi cloud."""
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, domain: str, entry: ConfigEntry, key: str) -> str:
    """Return the entity_id of one of the Zappi's entities, looked up by unique_id."""
    unique_id = f"{entry.entry_id}-{ZAPPI}-{key}"
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def _last_update(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's "Last update" sensor."""
    entity_id = _entity_id(hass, "sensor", entry, "device_data_timestamp")
    return hass.states.get(entity_id).state


def _charge_mode(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's charge mode select."""
    entity_id = _entity_id(hass, SELECT_DOMAIN, entry, "charge_mode")
    return hass.states.get(entity_id).state


def _select_eco(hass: HomeAssistant, entry: ConfigEntry):
    """Pick Eco in the Zappi's charge mode select, as a user does."""
    return hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: _entity_id(hass, SELECT_DOMAIN, entry, "charge_mode"),
            ATTR_OPTION: "Eco",
        },
        blocking=True,
    )


def _problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the warnings and errors logged by the integration or pymyenergi."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
    ]


# read


async def test_read(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """The captured replies set up the integration, and a second poll reuses the server."""
    # Set up the integration.
    await _set_up(hass, mock_config_entry)

    # The entry loads, the sensor shows the time in the captured status, and
    # nothing wrong is logged.
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _last_update(hass, mock_config_entry) == LAST_UPDATE
    assert _problems(caplog) == []

    # The integration asked the director which server to use, then that server
    # for the keys, the status and the history.
    paths = [request.url.path for request in _requests(cloud)]
    assert paths[:3] == ["/cgi-jstatus-E", "/cgi-get-app-key-", "/cgi-jstatus-*"]
    assert paths[3].startswith(f"/cgi-jdayhour-Z{ZAPPI}-")
    assert len(paths) == 4

    # Every request logged in with the user name of the config entry.
    user = mock_config_entry.data[CONF_USERNAME]
    logins = [request.headers["Authorization"] for request in _requests(cloud)]
    assert all(f'username="{user}"' in login for login in logins)

    # The next poll asks the server for the status again, not the director.
    await _next_update(hass, mock_config_entry)
    paths = [request.url.path for request in _requests(cloud)]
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
    assert _charge_mode(hass, cloud_integration) == "Fast"

    # Pick Eco. The integration sends the command and the cloud accepts it.
    await _select_eco(hass, cloud_integration)

    assert cloud["command"].call_count == 1
    assert _charge_mode(hass, cloud_integration) == "Eco"
    assert _problems(caplog) == []


# rejected_write


async def test_rejected_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command the cloud refuses is shown as accepted. That is a known bug.

    The cloud refuses with a 200 and {"status": "-12"}. pymyenergi counts every
    200 as success. When it checks the status, this test changes: the user gets
    an error and the select keeps its mode.
    """
    # The cloud refuses the command.
    cloud["command"].mock(side_effect=_login_then(_body("rejected_write/command.txt")))

    await _select_eco(hass, cloud_integration)

    # Today the select shows Eco and no error is shown.
    assert _charge_mode(hass, cloud_integration) == "Eco"
    assert _problems(caplog) == []


# failed_write


async def test_failed_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command that fails on the server shows the user an error and keeps the old mode."""
    # The server answers the command with 503, "service unavailable".
    cloud["command"].mock(**_error(503))

    with pytest.raises(HomeAssistantError) as error:
        await _select_eco(hass, cloud_integration)

    # The user sees the cause, the entry keeps working and the mode is the old one.
    assert "SERVICE_MAINTENANCE" in str(error.value)
    assert cloud_integration.state is ConfigEntryState.LOADED
    assert _charge_mode(hass, cloud_integration) == "Fast"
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
    cloud["status"].mock(side_effect=_login_then(status))

    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )
    assert entries
    assert all("-hub-" in entry.unique_id for entry in entries)
    assert _problems(caplog) == []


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
        await _next_update(hass, entry)

    # The entry stays loaded and the sensor unavailable. One line is logged, with
    # the cause and no traceback, however many polls fail.
    assert entry.state is ConfigEntryState.LOADED
    assert _last_update(hass, entry) == STATE_UNAVAILABLE
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    if cause:
        assert problems[0].getMessage().endswith(f"myenergi update failed: {cause}")

    # The cloud answers again, with a status from a minute later.
    later = _body("read/status.txt").replace("19:37:58", "19:38:58")
    cloud["status"].mock(side_effect=_login_then(later))
    await _next_update(hass, entry)

    # The sensor shows the new time and the log says the integration recovered.
    assert _last_update(hass, entry) == LAST_UPDATE_A_MINUTE_LATER
    assert any(
        "recovered" in r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO
    )


# unexpected_reply

UNEXPECTED_REPLIES = [
    pytest.param(_error(404), "NOT_FOUND", id="404"),
    pytest.param(
        {
            "side_effect": _login_then(
                (HERE / "unexpected_reply/error_object.json").read_text()
            )
        },
        None,  # the wording for a 200 with an unexpected body is unclear (#806)
        id="error-object",
    ),
    pytest.param(
        {
            "side_effect": _login_then(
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

# (reply, the cause Home Assistant shows). pymyenergi names the cause after the
# status. A reply without the header that names the server, such as the error
# page of a proxy, is reported as WrongCredentials whatever its status. That is
# misleading and changes with the pymyenergi fix (B1).
UNAVAILABLE_REPLIES = [
    *[
        pytest.param(_error(status), cause, id=f"{status}")
        for status, cause in [
            (429, "TOO_MANY_REQUESTS"),
            (500, "SERVER_ERROR"),
            (502, "UNKNOWN_ERROR_502"),
            (503, "SERVICE_MAINTENANCE"),
            (504, "UPSTREAM_TIMEOUT"),
        ]
    ],
    *[
        pytest.param(
            _error(status, server=None), "WrongCredentials", id=f"{status}-no-server"
        )
        for status in [429, 500, 502, 503, 504]
    ],
    pytest.param({"side_effect": httpx.ReadTimeout}, "TimeoutException", id="timeout"),
    pytest.param(
        {"side_effect": httpx.ConnectError(NO_DNS)}, NO_DNS, id="no-connection"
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

    await _set_up(hass, mock_config_entry)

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
    cloud["status"].mock(**_error(503))
    await _next_update(hass, cloud_integration)
    assert _last_update(hass, cloud_integration) == STATE_UNAVAILABLE

    # The director now names another server, and the cloud answers again.
    cloud["director"].mock(
        side_effect=_login_then(_body("read/director.txt"), server="s19.myenergi.net")
    )
    cloud["status"].mock(side_effect=_login_then(_body("read/status.txt")))
    await _next_update(hass, cloud_integration)

    # The poll went to the new server.
    assert cloud["status"].calls.last.request.url.host == "s19.myenergi.net"
    assert _last_update(hass, cloud_integration) == LAST_UPDATE
