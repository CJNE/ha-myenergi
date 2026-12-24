"""Diagnostics support for myenergi."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .history import mock_serials


def _hide_serials(message) -> str | None:
    """An error message as text, without the serial numbers it may hold."""
    if message is None:
        return None
    return re.sub(r"\d{6,}", "***", str(message))


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    status = {
        "entry_state": entry.state.value,
        "app_login": bool(
            entry.data.get(CONF_APP_EMAIL) and entry.data.get(CONF_APP_PASSWORD)
        ),
        # Why Home Assistant could not set up the entry
        "setup_error": _hide_serials(entry.reason),
    }
    # Only there when setup worked
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return {"status": status, "devices": [], "history": []}

    tariff = coordinator.tariff
    status["last_update_success"] = coordinator.last_update_success
    status["last_error"] = (
        None
        if coordinator.last_update_success
        else _hide_serials(coordinator.last_exception)
    )
    status["tariff_success"] = tariff.last_update_success if tariff else None
    status["tariff_error"] = (
        _hide_serials(tariff.last_exception)
        if tariff and not tariff.last_update_success
        else None
    )
    status["hub_firmware"] = coordinator.client.firmware_version

    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    aliases = mock_serials(all_devices)
    return {
        "status": status,
        "devices": [
            {**device.data, "sno": aliases[device.data["sno"]]}
            for device in all_devices
        ],
        "history": coordinator.changes.as_list(aliases),
    }
