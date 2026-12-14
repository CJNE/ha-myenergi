"""Test the diagnostics a user downloads to attach to an issue."""

import json

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import load_fixture_json

# Home Assistant's own test package from 2026.11, the community one before.
try:
    from pytest_homeassistant.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )
except ImportError:
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )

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


@pytest.mark.parametrize("site", [SITE])
async def test_diagnostics_hide_serial_numbers(
    hass: HomeAssistant, hass_client, init_integration: ConfigEntry
) -> None:
    """Diagnostics show each device's data, but no serial number.

    Users post diagnostics in public GitHub issues. The hub serial is also the
    myenergi login name, so no serial may appear in them.
    """
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, init_integration
    )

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
