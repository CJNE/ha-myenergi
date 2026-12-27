"""Test the diagnostics a user downloads to attach to an issue."""

import json
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from pymyenergi.exceptions import MyenergiException

from custom_components.myenergi.diagnostics import async_get_config_entry_diagnostics

from .. import load_diagnostics
from .. import next_poll
from .. import set_up_with_app_login
from ..account_api import AccountApi
from ..hub_api import HubApi

SITE = "eddi2_harvi2_zappi2"


def serial_numbers() -> list[str]:
    """Return every serial number in the recorded site."""
    return [
        str(device["sno"])
        for group in load_diagnostics(SITE)["devices"]
        for devices in group.values()
        for device in devices
        if "sno" in device
    ]


@pytest.mark.parametrize("site", [SITE])
async def test_diagnostics_replace_serial_numbers(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Diagnostics keep a serial number for every device, but never the real one.

    Users post diagnostics in public GitHub issues, so no real serial may appear
    in them. The serial is also an entity (the "Serial number" sensor), so each
    device keeps a stable, unique mock serial instead of a hidden value. That
    lets a diagnostics file be used as test input unchanged.
    """
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)
    again = await async_get_config_entry_diagnostics(hass, init_integration)

    text = json.dumps(diagnostics)
    for serial in serial_numbers():
        assert serial not in text
    devices = diagnostics["devices"]
    assert len(devices) == 6
    assert {device["deviceClass"] for device in devices} == {
        "EDDI",
        "ZAPPI",
        "HARVI",
    }
    mock_serials = [device["sno"] for device in devices]
    assert len(set(mock_serials)) == 6
    assert sorted(mock_serials) == list(range(90000001, 90000007))
    assert again == diagnostics


@pytest.mark.parametrize("site", [SITE])
async def test_diagnostics_show_status(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """A working install reports its state, logins and hub firmware."""
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    assert diagnostics["status"] == {
        "entry_state": "loaded",
        "app_login": False,
        "setup_error": None,
        "last_update_success": True,
        "last_error": None,
        "tariff_success": None,
        "tariff_error": None,
        "hub_firmware": "3401S5.007",
        "scan_interval": 60,
        "history_interval": 5,
        "fast_history_when_busy": True,
        "solar_sensor": False,
        "solar_energy_sensor": False,
    }


async def test_diagnostics_show_the_last_error_without_serials(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A failed poll is named, with serial numbers in the message hidden."""
    with patch(
        "pymyenergi.connection.Connection.get",
        side_effect=MyenergiException(
            "Unexpected response from /cgi-jstatus-Z10000021"
        ),
    ):
        await next_poll(hass, freezer)

    status = (await async_get_config_entry_diagnostics(hass, init_integration))[
        "status"
    ]

    assert status["last_update_success"] is False
    assert status["last_error"] == (
        "myenergi update failed: Unexpected response from /cgi-jstatus-Z***"
    )


async def test_diagnostics_after_a_failed_setup(
    hass: HomeAssistant, mock_config_entry: ConfigEntry
) -> None:
    """The download works when setup failed, which is when it is needed most."""
    with patch(
        "pymyenergi.connection.Connection.get",
        side_effect=MyenergiException("CONNECTION_ERROR"),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, mock_config_entry)

    assert diagnostics["devices"] == []
    assert diagnostics["history"] == []
    assert diagnostics["status"]["entry_state"] == "setup_retry"
    assert "CONNECTION_ERROR" in diagnostics["status"]["setup_error"]


@pytest.mark.parametrize(
    ("read_error", "is_success", "error"),
    [
        (None, True, None),
        (
            MyenergiException("No tariff for hub 10000000"),
            False,
            "Could not read the myenergi account tariff: No tariff for hub ***",
        ),
    ],
)
async def test_diagnostics_show_whether_the_tariff_was_read(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    read_error: MyenergiException | None,
    is_success: bool,
    error: str | None,
) -> None:
    """The tariff has a status of its own, apart from the devices."""
    account_api.read_error = read_error
    entry = await set_up_with_app_login(hass)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    status = diagnostics["status"]
    assert status["last_update_success"] is True
    assert status["tariff_success"] is is_success
    assert status["tariff_error"] == error
