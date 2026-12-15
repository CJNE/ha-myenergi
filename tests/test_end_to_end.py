"""End-to-end tests: the real pymyenergi against a fake myenergi cloud.

The other tests mock pymyenergi. These tests fake HTTP instead, one level
lower, so a pymyenergi release that breaks Home Assistant is caught here and
not by users. respx answers the library's httpx calls; nothing goes to the
network, and a request to any other URL fails the test.

The cloud sends the baseline site, tests/diagnostics/eddi2_harvi2_zappi2.json.
Commands are not tested here: pymyenergi's own tests check their URLs.
"""

import copy
import importlib.util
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
from homeassistant.helpers import entity_registry as er

from . import get_entity_id
from . import load_diagnostics
from .test_unavailable import _next_update
from .test_unavailable import _problems
from .test_unavailable import _states

SITE = "eddi2_harvi2_zappi2"
DIRECTOR = "https://director.myenergi.net/cgi-jstatus-E"
SERVER = "https://s18.myenergi.net"
# Every reply from myenergi names the server that holds the account.
ASN_HEADER = {"X_MYENERGI-asn": "s18.myenergi.net"}

# One history row per device. The cloud counts energy in watt-seconds. These
# add up to the same day totals as the history the other tests mock
# (tests/fixtures/history_zappi.json and history_eddi.json).
KWH = 3600 * 1000
HISTORY_ROW = {
    "gep": 10 * KWH,  # generated
    "imp": 4 * KWH,  # grid import
    "exp": 3 * KWH,  # grid export
    "h1d": 1 * KWH,  # green energy into the device
    "h1b": 1 * KWH,  # boosted energy into the device
    "pect1": 1 * KWH,  # clamp 1, the device's internal load
}


def _ok(**body) -> httpx.Response:
    """Return a successful myenergi reply."""
    return httpx.Response(200, headers=ASN_HEADER, **body)


def _history(request: httpx.Request) -> httpx.Response:
    """Answer a day history request (/cgi-jdayhour-Z<serial>-...)."""
    serial = re.search(r"jdayhour-[A-Z](\d+)-", request.url.path).group(1)
    return _ok(json={f"U{serial}": [HISTORY_ROW]})


@pytest.fixture
def cloud() -> Iterator[respx.MockRouter]:
    """Fake the myenergi cloud. A test changes the "status" route to fail."""
    site = load_diagnostics(SITE)
    with respx.mock(assert_all_called=False) as router:
        router.get(DIRECTOR).mock(return_value=_ok(json={}))
        router.get(f"{SERVER}/cgi-get-app-key-").mock(
            return_value=_ok(json=site["keys"])
        )
        router.get(f"{SERVER}/cgi-jstatus-*", name="status").mock(
            return_value=_ok(json=site["devices"])
        )
        router.get(url__regex=rf"{re.escape(SERVER)}/cgi-jdayhour-").mock(
            side_effect=_history
        )
        yield router


@pytest.fixture
async def cloud_integration(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> ConfigEntry:
    """Set up the integration against the fake cloud."""
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    return mock_config_entry


def _expected_states() -> dict[str, str]:
    """Return unique_id -> state from the diagnostics test's expected output.

    Each row there reads "unique_id | platform | ... | state".
    """
    with open(f"tests/diagnostics/snapshots/{SITE}.ambr") as file:
        rows = re.findall(r"^\s+'(.+)',$", file.read(), re.MULTILINE)
    return {row.split(" | ")[0]: row.split(" | ")[-1] for row in rows}


# The job for the minimum supported Home Assistant version uses an older test
# package without entity_registry_enabled_by_default, like tests/diagnostics.
@pytest.mark.skipif(
    importlib.util.find_spec("pytest_homeassistant") is None,
    reason="needs the pytest-homeassistant package",
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_entities_match_diagnostics_test(
    hass: HomeAssistant, cloud_integration: ConfigEntry
) -> None:
    """Every entity has the same state as in the diagnostics test.

    That test mocks pymyenergi; this one runs it on the cloud's HTTP replies,
    so both paths must give users the same entities and values.
    """
    expected = _expected_states()
    # The mocked history in the diagnostics test has no grid clamp total, so
    # there it is unknown. The real pymyenergi reports 0.0 for it.
    expected["10000021-ct_grid"] = "0.0"

    states = {
        entry.unique_id.removeprefix(f"{cloud_integration.entry_id}-"): hass.states.get(
            entry.entity_id
        ).state
        for entry in er.async_entries_for_config_entry(
            er.async_get(hass), cloud_integration.entry_id
        )
    }

    assert states == expected


async def test_setup_with_wrong_credentials_is_retried(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> None:
    """A 401 at setup makes Home Assistant retry the setup later.

    This is today's behaviour, not the goal: users are not asked to log in
    again. pymyenergi raises the same WrongCredentials for a 401 and for a
    server error page without myenergi's header, so the integration cannot
    tell them apart yet. Change this test together with that pymyenergi fix.
    """
    cloud.get(DIRECTOR).mock(
        return_value=httpx.Response(
            401, headers={"WWW-Authenticate": 'Digest realm="MyEnergi", nonce="1"'}
        )
    )

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not cloud.routes["status"].called


CLOUD_FAILURES = [
    pytest.param({"return_value": httpx.Response(503, headers=ASN_HEADER)}, id="503"),
    pytest.param(
        {"return_value": httpx.Response(502, html="<h1>Bad Gateway</h1>")},
        id="502-error-page",
    ),
    pytest.param({"side_effect": httpx.ReadTimeout}, id="timeout"),
    pytest.param({"side_effect": httpx.ConnectError}, id="no-connection"),
]


@pytest.mark.parametrize("failure", CLOUD_FAILURES)
async def test_setup_is_retried_when_cloud_fails(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    cloud: respx.MockRouter,
    failure: dict,
) -> None:
    """A server error, timeout or lost connection at setup is retried later."""
    cloud.routes["status"].mock(**failure)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize(
    "failure",
    [
        *CLOUD_FAILURES,
        pytest.param(
            {"return_value": _ok(json={"status": -14, "statustext": "Busy"})},
            id="200-error-object",
        ),
        pytest.param({"return_value": _ok(html="<h1>Maintenance</h1>")}, id="200-html"),
    ],
)
async def test_polling_failure_makes_entities_unavailable(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    failure: dict,
) -> None:
    """A failed poll makes every entity unavailable, logged once, until it recovers.

    Repeated failed polls add no log lines and no traceback. The next good
    reply brings every value back.
    """
    before = _states(hass, cloud_integration)
    status = cloud.routes["status"]
    good_reply = status.return_value

    status.mock(**failure)
    for _ in range(3):
        await _next_update(hass, cloud_integration)

    assert set(_states(hass, cloud_integration).values()) == {STATE_UNAVAILABLE}
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None

    status.mock(return_value=good_reply)
    await _next_update(hass, cloud_integration)

    assert _states(hass, cloud_integration) == before


async def test_missing_field_shows_unknown(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A value the cloud leaves out shows unknown; every other entity keeps its value."""
    entity_id = get_entity_id(
        hass, "sensor", f"{cloud_integration.entry_id}-10000021-charge_added"
    )
    before = _states(hass, cloud_integration)
    assert before[entity_id] not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

    devices = copy.deepcopy(load_diagnostics(SITE)["devices"])
    zappi = next(
        d for group in devices for d in group.get("zappi", []) if d["sno"] == 10000021
    )
    del zappi["che"]
    cloud.routes["status"].mock(return_value=_ok(json=devices))
    await _next_update(hass, cloud_integration)

    after = _states(hass, cloud_integration)
    assert after.pop(entity_id) == STATE_UNKNOWN
    before.pop(entity_id)
    assert after == before
    assert _problems(caplog) == []
