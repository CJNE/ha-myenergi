"""Rate limits, refused logins and private data, with the real pymyenergi.

Source: the status codes are set by the tests. That myenergi answers these
codes, and that a refused reply still names its server, is not captured.
The account API replies (tests/account_api.py) are app_derived.
"""

import json
from collections.abc import Iterator
from unittest.mock import AsyncMock
from unittest.mock import patch

import httpx
import pytest
import respx
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_PASSWORD
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.diagnostics import async_get_config_entry_diagnostics

from .. import create_mock_myenergi_config_entry
from .. import next_poll
from .. import tariff_state
from ..account_api import AccountApi
from ..const import MOCK_APP_CONFIG
from . import ZAPPI
from . import error_reply
from . import last_seen
from . import logged_in_requests
from . import select_eco
from . import set_up_cloud


def _rate_limited(retry_after: int) -> httpx.Response:
    return httpx.Response(
        429,
        headers={
            "X_MYENERGI-asn": "s99.myenergi.net",
            "Retry-After": str(retry_after),
        },
    )


async def test_rate_limit_at_setup(
    hass: HomeAssistant, cloud: respx.MockRouter, mock_config_entry: ConfigEntry
) -> None:
    """A 429 at setup is retried by Home Assistant, and names the cause."""
    cloud["status"].mock(return_value=_rate_limited(3600))

    await set_up_cloud(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.reason == "myenergi update failed: TOO_MANY_REQUESTS"
    assert hass.config_entries.flow.async_progress() == []


async def test_retry_after_is_not_honoured(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """GAP: after a 429 the hub is asked again at the normal interval.

    pymyenergi reads Retry-After for the app API only, so the integration never
    sees the wait the hub asks for.
    """
    cloud["status"].mock(return_value=_rate_limited(3600))
    await next_poll(hass, freezer)
    assert last_seen(hass, cloud_integration) == STATE_UNAVAILABLE
    asked = cloud["status"].call_count

    await next_poll(hass, freezer)

    assert cloud["status"].call_count > asked


async def test_rate_limited_command_is_not_sent_again(
    hass: HomeAssistant, cloud: respx.MockRouter, cloud_integration: ConfigEntry
) -> None:
    """A command answered with 429 shows an error and is sent once only."""
    cloud["command"].mock(return_value=_rate_limited(1))

    with pytest.raises(HomeAssistantError, match="TOO_MANY_REQUESTS"):
        await select_eco(hass, cloud_integration)

    assert cloud["command"].call_count == 1


async def test_refused_api_key_then_new_key(
    hass: HomeAssistant, cloud: respx.MockRouter, mock_config_entry: ConfigEntry
) -> None:
    """A 401 asks for a new API key, and the new key loads the entry."""
    working = cloud["status"].side_effect
    cloud["status"].mock(**error_reply(401))
    await set_up_cloud(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    cloud["status"].mock(side_effect=working)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_PASSWORD: "new-key"}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data[CONF_PASSWORD] == "new-key"


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, "invalid_auth"), (429, "cannot_connect"), (503, "cannot_connect")],
)
async def test_reconfigure_keeps_the_key_it_cannot_check(
    hass: HomeAssistant,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    status: int,
    error: str,
) -> None:
    """Reconfigure stores no API key that myenergi did not accept."""
    old = cloud_integration.data[CONF_PASSWORD]
    result = await cloud_integration.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_hub"}
    )
    cloud["status"].mock(**error_reply(status))

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-key"}
    )

    assert result["errors"] == {"base": error}
    assert cloud_integration.data[CONF_PASSWORD] == old


SECRETS = {
    CONF_USERNAME: "10000001",
    CONF_PASSWORD: "secret-api-key",
    CONF_APP_EMAIL: "someone@example.com",
    CONF_APP_PASSWORD: "secret-app-password",
}


@pytest.fixture
def account(cloud: respx.MockRouter) -> Iterator[AccountApi]:
    """Serve the account API over HTTP, so pymyenergi's app requests run for real."""
    api = AccountApi()
    api.cognito.access_token = "secret-token"

    async def answer(request: httpx.Request) -> httpx.Response:
        url = request.url.raw_path.decode()
        return httpx.Response(200, json=await api.send(request.method, url, oauth=True))

    cloud.route(host="myaccount.myenergi.com", name="account").mock(side_effect=answer)
    cloud.route(host="app-api.s18.myenergi.net").respond(json={"result": {"data": {}}})
    with patch("pymyenergi.connection.Cognito", api.cognito_class):
        yield api


@pytest.fixture
def pause() -> Iterator[AsyncMock]:
    """Record the waits before pymyenergi retries, without waiting."""
    with patch("pymyenergi.connection._pause") as waited:
        yield waited


async def test_account_rate_limit_waits_and_retries(
    hass: HomeAssistant,
    cloud: respx.MockRouter,
    account: AccountApi,
    pause: AsyncMock,
) -> None:
    """The account API's Retry-After is honoured, and the tariff still loads."""
    normal = cloud["account"].side_effect
    refused = []

    async def answer(request: httpx.Request) -> httpx.Response:
        if not refused:
            refused.append(request)
            return httpx.Response(429, headers={"Retry-After": "7"})
        return await normal(request)

    cloud["account"].mock(side_effect=answer)

    await set_up_cloud(
        hass, create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    )

    pause.assert_awaited_once_with(7)
    assert tariff_state(hass, "energy_supplier").state == "British Gas"


async def test_diagnostics_hold_no_private_data(
    hass: HomeAssistant, cloud: respx.MockRouter, account: AccountApi
) -> None:
    """A download from real replies has no serial number, login or token."""
    entry = create_mock_myenergi_config_entry(hass, data=SECRETS)
    await set_up_cloud(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert logged_in_requests(cloud)

    download = json.dumps(await async_get_config_entry_diagnostics(hass, entry))

    for secret in [*SECRETS.values(), ZAPPI, "secret-token"]:
        assert secret not in download
