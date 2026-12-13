"""Test every entity against the recorded two_of_each site.

two_of_each has two Eddis, two Zappis and two Harvis, each set up
differently (see tests/fixtures/sites/README.md).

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
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi import DOMAIN

from . import load_fixture_json

# Snapshots match one Home Assistant version: the one pinned in
# requirements_test.txt. The job for the minimum supported version uses the
# older test package, so these tests only run in the main job.
pytest.importorskip("pytest_homeassistant")

from pytest_homeassistant.common import snapshot_platform  # noqa: E402

SITE = "sites/two_of_each"

# Switches only exist for Libbi, and the site has no Libbi yet.
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SELECT, Platform.NUMBER]

pytestmark = pytest.mark.parametrize("site", [SITE])


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_myenergi")
@pytest.mark.parametrize("platform", PLATFORMS)
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    platform: Platform,
) -> None:
    """Each entity matches its stored snapshot."""
    with patch("custom_components.myenergi.PLATFORMS", [platform]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


async def test_every_device_is_created(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Each device in the API response becomes a device in Home Assistant."""
    serials = {
        device["sno"]
        for group in load_fixture_json(SITE)["devices"]
        for kind in ("eddi", "zappi", "harvi", "libbi")
        for device in group.get(kind, [])
    }

    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass), init_integration.entry_id
    )
    identifiers = set().union(*(device.identifiers for device in devices))

    assert {(DOMAIN, serial) for serial in serials} <= identifiers
