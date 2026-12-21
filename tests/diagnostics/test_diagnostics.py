"""Test the diagnostics a user downloads to attach to an issue."""

import json

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.myenergi.diagnostics import async_get_config_entry_diagnostics

from .. import load_diagnostics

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
