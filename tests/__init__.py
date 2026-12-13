"""Tests for myenergi integration."""

from __future__ import annotations

import json
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

# Home Assistant ships its own test package, pytest-homeassistant, from
# 2026.11. The CI job for the minimum supported Home Assistant still uses the
# older community package, so fall back to it (same pattern as Powercalc).
try:
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from .const import MOCK_CONFIG

TEST_CONFIG_ENTRY_ID = "77889900ab"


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
