"""HTTP tests: the real pymyenergi against a fake myenergi cloud.

The other tests mock pymyenergi. These tests fake HTTP instead, one level
lower, so a pymyenergi release that breaks Home Assistant is caught here and
not by users. respx answers the library's httpx calls; nothing goes to the
network, and a request to any other URL fails the test.

Each scenario has a folder next to this file (see README.md). The replies of
the cloud are in the capture.txt of the scenario, the output of its capture
script. Most
tests send the replies of read/ and swap one of them. Each checks what a user
sees: the state of the config entry, one entity, the error and the log. The
diagnostics tests check every entity.

The one entity is the Zappi's "Last update" sensor. It shows the time the
cloud last heard from the Zappi, so a poll that brought new data moves it.

The fake cloud checks the login only on the captured replies: a reply a test
swaps in (an error, a later status) is sent without that check.

Scenarios:
    read                  the captured replies
    write                 a command the cloud accepts
    rejected_write        a command the cloud refuses (shown as accepted, a known bug)
    failed_write          a command that fails with a server error
    no_devices            an account without devices
    unexpected_reply      replies that are not the status of the devices
    server_unavailable    the cloud does not answer, or answers with an error
"""

import logging
from collections.abc import AsyncIterator
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import respx
from freezegun.api import FrozenDateTimeFactory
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
from pymyenergi.zappi import CHARGE_MODES

from custom_components.myenergi import DOMAIN
from custom_components.myenergi.const import CONF_USERNAME

HERE = Path(__file__).parent
ZAPPI = "10000002"  # the serial in the capture

CHALLENGE = 'Digest realm="MyEnergi Telemetry", nonce="n", qop="auth", opaque="o"'
# The cloud answers a request without a login like this, as the capture shows.
CHALLENGE_REPLY = {"WWW-Authenticate": CHALLENGE, "X_MYENERGI-asn": "undefined"}

NEW_CHARGE_MODE = "Eco"  # the mode the tests switch the Zappi to


def _parse_capture(text: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Split the output of capture_read.sh into its settings and its replies.

    The output starts with `captured_at:` and `time_zone:` lines. Each reply
    follows as `=== GET <url>`, the status line, the server header, `--- body`
    and the body.
    """
    settings_text, *blocks = text.split("=== GET ")
    settings = dict(
        line.split(": ", 1) for line in settings_text.splitlines() if line.strip()
    )
    replies = []
    for block in blocks:
        head, body = block.split("--- body\n", 1)
        url, _status, server = head.strip().splitlines()
        replies.append(
            {
                "url": url.strip(),
                "server": server.split(": ", 1)[1].strip(),
                "body": body.strip(),
            }
        )
    return settings, replies


_SETTINGS, _REPLIES = _parse_capture((HERE / "read" / "capture.txt").read_text())
# The capture was made at this time, and the captured status carries it as the
# Zappi's last update. The clock is frozen at it, and the time zone is set,
# because the history request names the start of that local day in UTC.
CAPTURED_AT = datetime.fromisoformat(_SETTINGS["captured_at"]).astimezone(UTC)
TIME_ZONE = _SETTINGS["time_zone"]
# The captured replies in the order of the requests: the director, then the
# server it names.
CAPTURED = dict(zip(("director", "keys", "status", "history"), _REPLIES, strict=True))
SERVER = CAPTURED["director"]["server"]
# The paths of the requests a poll makes, and of the charge mode command.
ROUTES = {
    **{
        name: urlsplit(CAPTURED[name]["url"]).path
        for name in ("keys", "status", "history")
    },
    "command": f"/cgi-zappi-mode-Z{ZAPPI}-{CHARGE_MODES.index(NEW_CHARGE_MODE)}-0-0-0000",
}


def _captured_reply(scenario: str) -> str:
    """Return the body of the reply in tests/http/<scenario>/capture.txt."""
    _settings, replies = _parse_capture((HERE / scenario / "capture.txt").read_text())
    return replies[0]["body"]


def _text(scenario: str, name: str) -> str:
    """Return the content of the file tests/http/<scenario>/<name>."""
    return (HERE / scenario / name).read_text()


def _reply(body: str, server: str = SERVER) -> httpx.Response:
    """Return a reply of the cloud: status 200 and the server that holds the account."""
    return httpx.Response(200, headers={"X_MYENERGI-asn": server}, content=body)


def _error(status: int, server: str | None = SERVER) -> dict:
    """Return the arguments to make a route answer with an error status.

    Without a server, the reply lacks the header that names it, as an error
    page of a proxy does.
    """
    headers = {"X_MYENERGI-asn": server} if server else {}
    return {"return_value": httpx.Response(status, headers=headers)}


def _login_required(body: str, user_name: str) -> Callable:
    """Make a route answer the way myenergi does, with the login in the request.

    httpx sends no login with its first request, gets the challenge and repeats
    the request with the login. That is what the capture shows. The login is
    checked for the user name only: httpx computes the rest.
    """

    def answer(request: httpx.Request) -> httpx.Response:
        login = request.headers.get("Authorization")
        if login is None:
            return httpx.Response(401, headers=CHALLENGE_REPLY)
        if f'username="{user_name}"' not in login:
            return httpx.Response(401, headers={"X_MYENERGI-asn": SERVER})
        return _reply(body)

    return answer


def _entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    """Return the entity_id registered for a myenergi unique_id."""
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id, f"No {domain} entity with unique_id {unique_id}"
    return entity_id


async def _next_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run the next poll of the myenergi cloud."""
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()


def _problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return warnings and errors logged by the integration or pymyenergi."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
    ]


@pytest.fixture
async def cloud(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_config_entry: ConfigEntry
) -> AsyncIterator[respx.MockRouter]:
    """Fake the myenergi cloud with the captured replies.

    The routes are named after what they answer: director, keys, status,
    history and command. A test makes the cloud fail by changing one of them.
    """
    freezer.move_to(CAPTURED_AT)
    await hass.config.async_set_time_zone(TIME_ZONE)
    user_name = mock_config_entry.data[CONF_USERNAME]

    with respx.mock(assert_all_called=False) as router:
        router.get("https://director.myenergi.net/cgi-jstatus-E", name="director").mock(
            side_effect=_login_required(CAPTURED["director"]["body"], user_name)
        )
        for name in ("keys", "status", "history"):
            router.get(f"https://{SERVER}{ROUTES[name]}", name=name).mock(
                side_effect=_login_required(CAPTURED[name]["body"], user_name)
            )
        router.get(f"https://{SERVER}{ROUTES['command']}", name="command").mock(
            side_effect=lambda _: _reply(_captured_reply("write"))
        )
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


def _last_update(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's "Last update" sensor."""
    unique_id = f"{entry.entry_id}-{ZAPPI}-device_data_timestamp"
    return hass.states.get(_entity_id(hass, "sensor", unique_id)).state


def _charge_mode(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's charge mode select."""
    unique_id = f"{entry.entry_id}-{ZAPPI}-charge_mode"
    return hass.states.get(_entity_id(hass, SELECT_DOMAIN, unique_id)).state


def _status_one_minute_later() -> httpx.Response:
    """Return the captured status, as the Zappi reported it a minute later."""
    captured = f"{CAPTURED_AT:%H:%M:%S}"
    later = f"{CAPTURED_AT + timedelta(minutes=1):%H:%M:%S}"
    return _reply(CAPTURED["status"]["body"].replace(captured, later))


def _requests_with_login(cloud: respx.MockRouter) -> list[str]:
    """Return the paths the cloud was asked for, leaving out the login challenges."""
    return [
        call.request.url.path
        for call in cloud.calls
        if "Authorization" in call.request.headers
    ]


# read


async def test_read(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """The captured replies set up the integration; the cloud sees the expected requests.

    The director is asked once which server holds the account, and a second
    poll goes straight to that server. The first request of all gets the
    login challenge from the cloud, which is why the director route is called
    twice for one logged-in request.
    """
    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _last_update(hass, mock_config_entry) == CAPTURED_AT.isoformat()
    assert _problems(caplog) == []
    assert _requests_with_login(cloud) == [
        "/cgi-jstatus-E",
        ROUTES["keys"],
        ROUTES["status"],
        ROUTES["history"],
    ]

    await _next_update(hass, mock_config_entry)

    requested = _requests_with_login(cloud)
    assert requested.count("/cgi-jstatus-E") == 1
    assert requested.count(ROUTES["status"]) == 2
    assert cloud["director"].call_count == 2  # the challenge and the request


def _select_new_charge_mode(hass: HomeAssistant, entry: ConfigEntry):
    """Switch the Zappi's charge mode select to the new mode, as a user does."""
    entity_id = _entity_id(hass, SELECT_DOMAIN, f"{entry.entry_id}-{ZAPPI}-charge_mode")
    return hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: NEW_CHARGE_MODE},
        blocking=True,
    )


# write


async def test_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command the cloud accepts changes the charge mode and logs no problem."""
    assert _charge_mode(hass, cloud_integration) == "Fast"

    await _select_new_charge_mode(hass, cloud_integration)

    assert cloud["command"].call_count == 1
    assert _charge_mode(hass, cloud_integration) == NEW_CHARGE_MODE
    assert _problems(caplog) == []


# rejected_write


async def test_rejected_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command the cloud refuses is shown as accepted. That is a known bug.

    The cloud refuses with a 200 and `{"status": "-12"}` (captured on 19 Dec
    2026, for a serial that does not exist; here it answers the Zappi's own
    command). pymyenergi counts every 200 as success, so the select shows the
    new mode and the user gets no error.

    This test records today's behaviour, for comparison with a failed write.
    When pymyenergi checks the status, it changes: the user gets an error and
    the select keeps its mode.
    """
    cloud["command"].mock(
        side_effect=lambda _: _reply(_captured_reply("rejected_write"))
    )

    await _select_new_charge_mode(hass, cloud_integration)

    assert _charge_mode(hass, cloud_integration) == NEW_CHARGE_MODE
    assert _problems(caplog) == []


# failed_write


async def test_failed_write(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A command that fails on the server shows the user an error and keeps the old mode.

    The server answers the command with a 503. The error reaches the user, not
    only the log: no traceback and no entry that stops working.
    """
    cloud["command"].mock(**_error(503))

    with pytest.raises(HomeAssistantError) as failed:
        await _select_new_charge_mode(hass, cloud_integration)

    assert "SERVICE_MAINTENANCE" in str(failed.value)
    assert cloud_integration.state is ConfigEntryState.LOADED
    assert _charge_mode(hass, cloud_integration) == "Fast"
    assert [record for record in caplog.records if record.exc_info] == []


# no_devices


async def test_no_devices(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """An account without devices loads with the hub's entities only."""
    cloud["status"].mock(
        side_effect=lambda _: _reply(_text("no_devices", "status.json"))
    )

    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )
    assert entries
    assert all("-hub-" in entry.unique_id for entry in entries)
    assert _problems(caplog) == []


# unexpected_reply and server_unavailable: what the log and the entity show


async def _assert_outage_and_recovery(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    entry: ConfigEntry,
    failing: dict,
    cause: str | None,
) -> None:
    """Make the status fail for three polls, then recover.

    The entry stays loaded and the entity unavailable. One line is logged, with
    the cause and no traceback, however many polls fail. The next good reply
    brings the values back with the new time the Zappi reported.
    """
    cloud["status"].mock(**failing)
    for _ in range(3):
        await _next_update(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _last_update(hass, entry) == STATE_UNAVAILABLE
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    if cause:
        assert problems[0].getMessage().endswith(f"myenergi update failed: {cause}")

    cloud["status"].mock(side_effect=lambda _: _status_one_minute_later())
    await _next_update(hass, entry)

    assert _last_update(hass, entry) == (CAPTURED_AT + timedelta(minutes=1)).isoformat()
    recovered = [r for r in caplog.records if r.levelno == logging.INFO]
    assert any("recovered" in record.getMessage() for record in recovered)


# unexpected_reply

UNEXPECTED_REPLIES = [
    pytest.param(_error(404), "NOT_FOUND", id="404"),
    pytest.param(
        {
            "side_effect": lambda _: _reply(
                _text("unexpected_reply", "error_object.json")
            )
        },
        # The wording for a 200 with an unexpected body is unclear (#806).
        None,
        id="error-object",
    ),
    pytest.param(
        {
            "side_effect": lambda _: _reply(
                _text("unexpected_reply", "maintenance.html")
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

# (reply, cause named in Home Assistant). pymyenergi names the cause after the
# HTTP status. A reply without the header that names the server, such as a
# proxy's error page, is reported as WrongCredentials whatever its status; that
# is misleading and changes with the pymyenergi fix (see the plan for B1).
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
    # pymyenergi passes httpx's own error through, with its message.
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
    cloud["status"].mock(**_error(503))
    await _next_update(hass, cloud_integration)
    assert _last_update(hass, cloud_integration) == STATE_UNAVAILABLE

    new_server = "s19.myenergi.net"
    cloud["director"].mock(
        side_effect=lambda _: _reply(CAPTURED["director"]["body"], new_server)
    )
    for name in ("keys", "status", "history"):
        cloud.get(f"https://{new_server}{ROUTES[name]}", name=f"{name} new").mock(
            side_effect=lambda _, name=name: _reply(CAPTURED[name]["body"], new_server)
        )
    await _next_update(hass, cloud_integration)

    assert cloud["status new"].called
    assert _last_update(hass, cloud_integration) == CAPTURED_AT.isoformat()
