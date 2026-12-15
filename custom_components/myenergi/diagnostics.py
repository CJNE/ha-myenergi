"""Diagnostics support for myenergi."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

# Users post diagnostics in public issues. Device serial numbers identify an
# install, and the hub serial is the myenergi login name.
TO_REDACT = {"sno"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    return {
        "devices": [async_redact_data(device.data, TO_REDACT) for device in all_devices]
    }
