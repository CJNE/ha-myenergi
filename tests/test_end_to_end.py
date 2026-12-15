"""End-to-end tests: the real pymyenergi against a fake myenergi cloud.

The other tests mock pymyenergi. These tests fake HTTP instead, one level
lower, so a pymyenergi release that breaks Home Assistant is caught here and
not by users. respx answers the library's httpx calls; nothing goes to the
network, and a request to any other URL fails the test.

Each test checks what users see for one kind of reply: the state of the
config entry, the reason Home Assistant gives, one entity, and the log. The
diagnostics tests check every entity. Commands are not tested here:
pymyenergi's own tests check their URLs.

The cloud sends the baseline site, tests/diagnostics/eddi2_harvi2_zappi2.json.
"""

import copy
import re
from collections.abc import Iterator

import httpx
import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from . import get_entity_id
from . import load_diagnostics
from .test_unavailable import _next_update
from .test_unavailable import _problems

SITE = "eddi2_harvi2_zappi2"
DIRECTOR = "https://director.myenergi.net/cgi-jstatus-E"
SERVER = "s18.myenergi.net"
# Zappi 1's grid power: the sum of its three grid clamps in the site file.
GRID_POWER = "10000021-power-ct_grid"
GRID_POWER_STATE = "16700"


def _ok(server: str = SERVER, **body) -> httpx.Response:
    """Return a successful myenergi reply.

    Every reply from myenergi names the server that holds the account.
    """
    return httpx.Response(200, headers={"X_MYENERGI-asn": server}, **body)


def _history(request: httpx.Request) -> httpx.Response:
    """Answer a day history request (/cgi-jdayhour-Z<serial>-...) with no rows."""
    serial = re.search(r"jdayhour-[A-Z](\d+)-", request.url.path).group(1)
    return _ok(request.url.host, json={f"U{serial}": []})


def _add_server(router: respx.MockRouter, server: str, status_route: str) -> None:
    """Make a myenergi server answer with the baseline site."""
    site = load_diagnostics(SITE)
    url = f"https://{server}"
    router.get(f"{url}/cgi-get-app-key-").mock(
        return_value=_ok(server, json=site["keys"])
    )
    router.get(f"{url}/cgi-jstatus-*", name=status_route).mock(
        return_value=_ok(server, json=site["devices"])
    )
    router.get(url__regex=rf"{re.escape(url)}/cgi-jdayhour-").mock(side_effect=_history)


@pytest.fixture
def cloud() -> Iterator[respx.MockRouter]:
    """Fake the myenergi cloud.

    A test makes it fail by changing the "status" route, which answers the
    request for the status of all devices.
    """
    with respx.mock(assert_all_called=False) as router:
        router.get(DIRECTOR, name="director").mock(return_value=_ok(json={}))
        _add_server(router, SERVER, "status")
        yield router


async def _set_up(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _grid_power(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of Zappi 1's grid power sensor."""
    entity_id = get_entity_id(hass, "sensor", f"{entry.entry_id}-{GRID_POWER}")
    return hass.states.get(entity_id).state


@pytest.fixture
async def cloud_integration(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> ConfigEntry:
    """Set up the integration against the fake cloud."""
    await _set_up(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    return mock_config_entry


async def test_good_reply(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
) -> None:
    """A normal reply sets up the integration with values and logs no problem.

    The director is asked once which server holds the account; the next poll
    goes straight to that server.
    """
    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _grid_power(hass, mock_config_entry) == GRID_POWER_STATE
    assert _problems(caplog) == []

    await _next_update(hass, mock_config_entry)

    assert cloud.routes["director"].call_count == 1
    assert cloud.routes["status"].call_count == 2


def _reply(status: int, asn_header: bool) -> dict:
    """Return a failed reply, with or without myenergi's server header."""
    headers = {"X_MYENERGI-asn": SERVER} if asn_header else {}
    return {"return_value": httpx.Response(status, headers=headers)}


NO_DNS = "[Errno -3] Temporary failure in name resolution"

# (reply, cause named in Home Assistant). pymyenergi names the cause after
# the HTTP status. A reply without myenergi's server header, such as a proxy's
# error page, is reported as WrongCredentials whatever its status; that is
# misleading, and changes together with the pymyenergi fix.
FAILED_REPLIES = [
    *[
        pytest.param(_reply(status, True), cause, id=f"{status}")
        for status, cause in [
            (401, "WrongCredentials"),
            (404, "NOT_FOUND"),
            (429, "TOO_MANY_REQUESTS"),
            (500, "SERVER_ERROR"),
            (502, "UNKNOWN_ERROR_502"),
            (503, "SERVICE_MAINTENANCE"),
            (504, "UPSTREAM_TIMEOUT"),
        ]
    ],
    *[
        pytest.param(
            _reply(status, False), "WrongCredentials", id=f"{status}-no-asn-header"
        )
        for status in [401, 404, 429, 500, 502, 503, 504]
    ],
    pytest.param({"side_effect": httpx.ReadTimeout}, "TimeoutException", id="timeout"),
    pytest.param(
        # pymyenergi passes httpx's own error through, with its message.
        {"side_effect": httpx.ConnectError(NO_DNS)},
        NO_DNS,
        id="no-connection",
    ),
]


@pytest.mark.parametrize(("reply", "cause"), FAILED_REPLIES)
async def test_setup_failure_is_retried(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
    reply: dict,
    cause: str,
) -> None:
    """A failed reply at setup is retried later, and Home Assistant shows the cause.

    A 401 is retried too: users are not asked to log in again. pymyenergi
    raises the same WrongCredentials for a 401 and for a reply without
    myenergi's header, so the integration cannot tell them apart yet.
    """
    cloud.routes["status"].mock(**reply)

    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.reason == f"myenergi update failed: {cause}"


async def test_wrong_credentials_at_director_is_retried(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> None:
    """Wrong hub credentials, refused by the director, are retried like an outage.

    The director answers the Digest login with 401 twice: once to ask for
    credentials and once to refuse them. No device data is requested.
    """
    cloud.routes["director"].mock(
        return_value=httpx.Response(
            401, headers={"WWW-Authenticate": 'Digest realm="MyEnergi", nonce="1"'}
        )
    )

    await _set_up(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.reason == "myenergi update failed: WrongCredentials"
    assert cloud.routes["director"].call_count == 2
    assert not cloud.routes["status"].called


@pytest.mark.parametrize(
    ("reply", "cause"),
    [
        *FAILED_REPLIES,
        pytest.param(
            {"return_value": _ok(json={"status": -14, "statustext": "Busy"})},
            None,
            id="200-error-object",
        ),
        pytest.param(
            {"return_value": _ok(html="<h1>Maintenance</h1>")},
            None,
            id="200-html",
        ),
    ],
)
async def test_polling_failure_makes_entities_unavailable(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    reply: dict,
    cause: str | None,
) -> None:
    """A failed poll makes entities unavailable and is logged once, until it recovers.

    The log line names the cause and has no traceback; repeated failed polls
    add no lines. The entry stays loaded and the next good reply brings the
    values back. The wording for a 200 with an unexpected body is unclear
    today (#806), so it is not checked.
    """
    status = cloud.routes["status"]
    good_reply = status.return_value

    status.mock(**reply)
    for _ in range(3):
        await _next_update(hass, cloud_integration)

    assert cloud_integration.state is ConfigEntryState.LOADED
    assert _grid_power(hass, cloud_integration) == STATE_UNAVAILABLE
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    if cause:
        assert problems[0].getMessage().endswith(f"myenergi update failed: {cause}")

    status.mock(return_value=good_reply)
    await _next_update(hass, cloud_integration)

    assert _grid_power(hass, cloud_integration) == GRID_POWER_STATE


async def test_moves_to_the_server_the_director_names_after_an_error(
    hass: HomeAssistant, cloud: respx.MockRouter, cloud_integration: ConfigEntry
) -> None:
    """After a server error, the next poll asks the director again and follows it.

    myenergi moves accounts between servers. The integration recovers on the
    new server without a restart.
    """
    cloud.routes["status"].mock(**_reply(503, True))
    await _next_update(hass, cloud_integration)
    assert _grid_power(hass, cloud_integration) == STATE_UNAVAILABLE

    cloud.routes["director"].mock(return_value=_ok("s19.myenergi.net", json={}))
    _add_server(cloud, "s19.myenergi.net", "status s19")
    await _next_update(hass, cloud_integration)

    assert cloud.routes["director"].call_count == 2
    assert cloud.routes["status s19"].called
    assert _grid_power(hass, cloud_integration) == GRID_POWER_STATE


async def test_missing_field_shows_unknown(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A value the cloud leaves out shows unknown; the device's other values stay."""
    charge_added = get_entity_id(
        hass, "sensor", f"{cloud_integration.entry_id}-10000021-charge_added"
    )
    assert hass.states.get(charge_added).state == "0"

    devices = copy.deepcopy(load_diagnostics(SITE)["devices"])
    zappi = next(
        device
        for group in devices
        for device in group.get("zappi", [])
        if device["sno"] == 10000021
    )
    del zappi["che"]
    cloud.routes["status"].mock(return_value=_ok(json=devices))
    await _next_update(hass, cloud_integration)

    assert hass.states.get(charge_added).state == STATE_UNKNOWN
    assert _grid_power(hass, cloud_integration) == GRID_POWER_STATE
    assert _problems(caplog) == []
