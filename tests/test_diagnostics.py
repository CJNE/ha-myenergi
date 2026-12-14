"""Test the diagnostics a user downloads to attach to an issue."""

import json
from http import HTTPStatus

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from . import load_fixture_json

SITE = "sites/two_of_each"


def serial_numbers() -> list[str]:
    """Return every serial number in the recorded site."""
    return [
        str(device["sno"])
        for group in load_fixture_json(SITE)["devices"]
        for devices in group.values()
        for device in devices
        if "sno" in device
    ]


async def download_diagnostics(hass: HomeAssistant, hass_client, entry: ConfigEntry):
    """Download the diagnostics of a config entry, as a user does from the UI.

    The test packages for older Home Assistant versions have no helper for
    this, so the request is made here.
    """
    assert await async_setup_component(hass, "diagnostics", {})
    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert response.status == HTTPStatus.OK
    return (await response.json())["data"]


@pytest.mark.parametrize("site", [SITE])
async def test_diagnostics_hide_serial_numbers(
    hass: HomeAssistant, hass_client, init_integration: ConfigEntry
) -> None:
    """Diagnostics show each device's data, but no serial number.

    Users post diagnostics in public GitHub issues. The hub serial is also the
    myenergi login name, so no serial may appear in them.
    """
    diagnostics = await download_diagnostics(hass, hass_client, init_integration)

    text = json.dumps(diagnostics)
    serials = serial_numbers()
    assert len(serials) == 6
    for serial in serials:
        assert serial not in text
    assert len(diagnostics["devices"]) == 6
    assert {device["deviceClass"] for device in diagnostics["devices"]} == {
        "EDDI",
        "ZAPPI",
        "HARVI",
    }
