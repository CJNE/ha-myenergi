"""Snapshot every entity the integration creates for each recorded site.

A snapshot stores each entity's registry entry (unique_id, name, device class,
unit, state class) and its state. Any change to what users see makes these
tests fail with a diff. If the change is intended, update the snapshots with
`pytest tests/test_snapshots.py --snapshot-update` and mention the change in the
pull request.
"""

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

# Snapshots match one Home Assistant version: the one pinned in
# requirements_test.txt. The job for the minimum supported version uses the
# older test package, so these tests only run in the main job.
pytest.importorskip("pytest_homeassistant")

from pytest_homeassistant.common import snapshot_platform  # noqa: E402

SITES = [
    "client",
    "sites/two_of_each",
    "sites/eddi_zappi_harvi_three_phase",
    "sites/zappi_harvi_single_phase",
    "sites/zappi_ct6_missing",
    "sites/zappi_fast_charging",
]

# Switches only exist for Libbi, and no recorded site has a Libbi yet.
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SELECT, Platform.NUMBER]


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_myenergi")
@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("site", SITES)
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    platform: Platform,
) -> None:
    """Each entity on each site matches its stored snapshot."""
    with patch("custom_components.myenergi.PLATFORMS", [platform]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)
