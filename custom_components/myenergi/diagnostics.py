"""Diagnostics support for myenergi."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .history import mock_serials


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    aliases = mock_serials(all_devices)
    return {
        "devices": [
            {**device.data, "sno": aliases[device.data["sno"]]}
            for device in all_devices
        ],
        "history": coordinator.changes.as_list(aliases),
    }
