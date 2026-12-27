"""Diagnostics support for myenergi."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import CONF_FAST_HISTORY
from .const import CONF_HISTORY_INTERVAL
from .const import CONF_SOLAR_ENERGY_SENSOR
from .const import CONF_SOLAR_POWER_SENSOR
from .coordinator import HISTORY_INTERVAL


def _last_error(coordinator: DataUpdateCoordinator[Any] | None) -> str | None:
    """Why the coordinator's last read failed, without serial numbers.

    None when the last read worked, or without a coordinator.
    """
    if coordinator is None or coordinator.last_update_success:
        return None
    return _hide_serials(coordinator.last_exception)


def _hide_serials(message: object) -> str | None:
    """An error message as text. Long numbers are hidden: they can be serials."""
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
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return {"status": status, "devices": [], "history": []}

    coordinator = runtime_data.devices
    # None without the app login
    tariff = runtime_data.tariff
    status["last_update_success"] = coordinator.last_update_success
    status["last_error"] = _last_error(coordinator)
    status["tariff_success"] = tariff.last_update_success if tariff else None
    status["tariff_error"] = _last_error(tariff)
    status["hub_firmware"] = coordinator.client.firmware_version
    status["scan_interval"] = coordinator.update_interval.total_seconds()
    status["history_interval"] = entry.options.get(
        CONF_HISTORY_INTERVAL, HISTORY_INTERVAL.total_seconds() / 60
    )
    status["fast_history_when_busy"] = entry.options.get(CONF_FAST_HISTORY, True)
    status["solar_sensor"] = CONF_SOLAR_POWER_SENSOR in entry.options
    status["solar_energy_sensor"] = CONF_SOLAR_ENERGY_SENSOR in entry.options

    # Don't cause a refresh when fetching devices
    all_devices = await coordinator.client.get_devices("all", False)
    aliases = coordinator.changes.aliases_for(all_devices)
    return {
        "status": status,
        "devices": [
            {**device.data, "sno": aliases[device.data["sno"]]}
            for device in all_devices
        ],
        "history": coordinator.changes.as_list(),
    }
