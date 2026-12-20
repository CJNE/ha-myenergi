"""Tests for myenergi integration."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

# Home Assistant ships its own test package, pytest-homeassistant, from
# 2026.11. The CI job for the minimum supported Home Assistant still uses the
# older community package, so fall back to it (same pattern as Powercalc).
try:
    from pytest_homeassistant.common import MockConfigEntry
    from pytest_homeassistant.common import async_fire_time_changed  # noqa: F401
except ImportError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: F401

from .const import MOCK_CONFIG

TEST_CONFIG_ENTRY_ID = "77889900ab"

# Pass as the value to the set_device_field fixture to leave a field out.
REMOVED = object()


def get_entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    """Return the entity_id registered for a myenergi unique_id.

    Tests look entities up by unique_id, not by a hard-coded entity_id. The
    unique_id is the stable contract with users; Home Assistant changes how it
    builds new entity_ids between releases.
    """
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id, f"No {domain} entity with unique_id {unique_id}"
    return entity_id


def load_fixture_json(name: str) -> Any:
    """Load a JSON file from tests/fixtures/."""
    with open(f"tests/fixtures/{name}.json") as json_file:
        data = json.load(json_file)
        return data


# What the myenergi cloud reports about the hub. Every diagnostics file in
# tests/diagnostics/ is combined with this, so a user's download is all a test
# needs from a site.
HUB = {"asn": "s18.myenergi.net", "fwv": "3401S5.007"}
HUB_SERIAL = "10000000"
SITE_NAME = "Test Site"
# deviceClass in a diagnostics file -> (group in the cloud reply, key letter)
DEVICE_KINDS = {
    "EDDI": ("eddi", "E"),
    "HARVI": ("harvi", "H"),
    "LIBBI": ("libbi", "L"),
    "ZAPPI": ("zappi", "Z"),
}


def load_diagnostics(name: str) -> dict:
    """Load tests/diagnostics/<name>.json as the reply the myenergi cloud sends."""
    with open(f"tests/diagnostics/{name}.json") as json_file:
        return diagnostics_to_site(json.load(json_file))


def diagnostics_to_site(download: dict) -> dict:
    """Turn a diagnostics download into the reply the myenergi cloud sends.

    Only the `data` section is used; the others (home_assistant,
    custom_components, integration_manifest, setup_times, issues) may be there or
    not. `data` lists the devices as `{"devices": [...]}`, or, in older releases,
    as a dict keyed by serial. Each device keeps the serial it has in the file.
    The hub entry and the device names ("Test Zappi 1", numbered per kind in file
    order) are added here.
    """
    data = download["data"]
    devices = data["devices"] if "devices" in data else list(data.values())

    groups = {group: [] for group, _ in DEVICE_KINDS.values()}
    names = []
    for device in devices:
        group, letter = DEVICE_KINDS[device["deviceClass"]]
        groups[group].append(device)
        number = len(groups[group])
        names.append(
            {"key": f"{letter}{device['sno']}", "val": f"Test {group.title()} {number}"}
        )
    # The cloud lists Eddi, Zappi, Harvi, Libbi in that order.
    names.sort(key=lambda item: "EZHL".index(item["key"][0]))
    return {
        "keys": {
            f"H{HUB_SERIAL}": [*names, {"key": "siteName", "val": SITE_NAME}],
        },
        "devices": [{group: found} for group, found in groups.items()] + [HUB],
    }


def load_site(name: str) -> dict:
    """Return the cloud reply for a diagnostics file, or for an older fixture."""
    if os.path.exists(f"tests/diagnostics/{name}.json"):
        return load_diagnostics(name)
    return load_fixture_json(name)


def create_mock_myenergi_config_entry(
    hass: HomeAssistant,
    data: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> ConfigEntry:
    """Add a myenergi config entry to Home Assistant and return it."""
    config_entry: MockConfigEntry = MockConfigEntry(
        entry_id=TEST_CONFIG_ENTRY_ID,
        domain=DOMAIN,
        data=data or MOCK_CONFIG,
        title="",
        options=options or {},
    )
    config_entry.add_to_hass(hass)
    return config_entry


async def next_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run the next scheduled poll of the myenergi cloud.

    Refreshing the coordinator directly keeps the tests independent of how
    each Home Assistant version schedules its timers.
    """
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()


def states(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the state of every enabled entity of the config entry."""
    return {
        entity.entity_id: hass.states.get(entity.entity_id).state
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if not entity.disabled
    }


def logged_problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return warnings and errors logged by the integration or pymyenergi."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
    ]
