"""Global fixtures for myenergi integration."""

import asyncio
from collections.abc import Awaitable
from collections.abc import Callable
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import REMOVED
from . import create_mock_myenergi_config_entry
from . import load_diagnostics
from . import load_fixture_json
from . import next_poll
from .account_api import AccountApi


@pytest.fixture(name="auto_enable_custom_integrations", autouse=True)
def auto_enable_custom_integrations(
    hass: Any,
    enable_custom_integrations: Any,  # noqa: F811
) -> None:
    """Enable custom integrations defined in the test dir."""


# This fixture is used to prevent HomeAssistant from attempting to create and dismiss persistent
# notifications. These calls would fail without this fixture since the persistent_notification
# integration is never loaded during a test.
@pytest.fixture(name="skip_notifications", autouse=True)
def skip_notifications_fixture():
    """Skip notification calls."""
    with (
        patch("homeassistant.components.persistent_notification.async_create"),
        patch("homeassistant.components.persistent_notification.async_dismiss"),
    ):
        yield


@pytest.fixture
def site() -> str:
    """Return the recorded API response that the mocked myenergi cloud sends.

    Names are diagnostics files in tests/diagnostics/, without .json. Pick another
    one with @pytest.mark.parametrize("site", ["zappi1"]).
    """
    return "eddi2_harvi2_zappi2"


@pytest.fixture
def site_data(site: str) -> dict:
    """Return the reply the mocked myenergi cloud sends; tests may change it."""
    return load_diagnostics(site)


@pytest.fixture
def zappi_3(site_data: dict) -> None:
    """Turn every Zappi of the recorded site into a Zappi 3 in Eco+ mode.

    Name it before `init_integration` in `usefixtures`.
    """
    for group in site_data["devices"]:
        for zappi in group.get("zappi", []):
            zappi.update(fwv="5500S5.826", zmo=3)


@pytest.fixture
def mock_myenergi(site_data: dict):
    """Make pymyenergi return a recorded site instead of calling the cloud."""
    with (
        patch(
            "pymyenergi.client.MyenergiClient.fetch_data",
            return_value=site_data,
        ),
        patch(
            "pymyenergi.zappi.Zappi.fetch_history_data",
            return_value=load_fixture_json("history_zappi"),
        ),
        patch(
            "pymyenergi.eddi.Eddi.fetch_history_data",
            return_value=load_fixture_json("history_eddi"),
        ),
        patch(
            "pymyenergi.libbi.Libbi.fetch_history_data",
            return_value=load_fixture_json("history_libbi"),
        ),
        # Libbi reads its charge target from the app API, which needs a login.
        patch("pymyenergi.libbi.Libbi.refresh_extra"),
        # A Zappi reads its export margin from the app API, which needs a login.
        patch("pymyenergi.connection.Connection.trpc_get", return_value={}),
    ):
        yield


@pytest.fixture
def mock_config_entry(hass: HomeAssistant) -> ConfigEntry:
    """Return a myenergi config entry added to Home Assistant."""
    return create_mock_myenergi_config_entry(hass)


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
) -> ConfigEntry:
    """Set up the integration with the mocked myenergi cloud."""
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.fixture
def account_api() -> Iterator[AccountApi]:
    """Fake the myenergi account API, which entries with an app login talk to.

    Change its data before the entry is set up (see tests/account_api.py).
    """
    api = AccountApi()

    async def send(connection, method, url, json=None, oauth=False):
        # As the real app request does: sign in or renew the token first
        await asyncio.to_thread(connection.checkAndUpdateToken)
        return await api.send(method, url, json, oauth)

    with (
        patch("pymyenergi.connection.Cognito", api.cognito_class),
        patch("pymyenergi.connection.Connection.send", new=send),
        # A Zappi reads its export margin from the app API.
        patch("pymyenergi.connection.Connection.trpc_get", return_value={}),
    ):
        yield api


@pytest.fixture
def set_device_field(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
) -> Callable[[int, str, Any], Awaitable[None]]:
    """Return a function that changes one field of one device, then polls.

    `await set_device_field(10000021, "sta", 3)` makes the mocked cloud send
    sta=3 for the device with that serial, then moves the clock on to the next
    poll, so entity states show the new value. Pass REMOVED to leave the field
    out.
    """

    async def set_field(serial: int, field: str, value: Any) -> None:
        device = next(
            item
            for group in site_data["devices"]
            for devices in group.values()
            if isinstance(devices, list)
            for item in devices
            if item["sno"] == serial
        )
        if value is REMOVED:
            device.pop(field, None)
        else:
            device[field] = value
        await next_poll(hass, freezer)

    return set_field


@pytest.fixture(name="error_on_get_data")
def error_get_data_fixture():
    """Make every poll of the myenergi cloud raise an unexpected error."""
    with patch(
        "pymyenergi.client.MyenergiClient.refresh",
        side_effect=Exception,
    ):
        yield
