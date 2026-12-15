"""Diagnostics support for myenergi."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

# Users post diagnostics in public issues. Device serial numbers identify an
# install, and the hub serial is the myenergi login name. Each device gets a mock
# serial instead (90000001, 90000002, ... in order of the real serials): the
# serial is an entity, so the file stays usable as test input.
FIRST_MOCK_SERIAL = 90000001


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    mock_serials = {
        device.data["sno"]: FIRST_MOCK_SERIAL + index
        for index, device in enumerate(
            sorted(all_devices, key=lambda device: device.data["sno"])
        )
    }
    return {
        "devices": [
            {**device.data, "sno": mock_serials[device.data["sno"]]}
            for device in all_devices
        ]
    }
