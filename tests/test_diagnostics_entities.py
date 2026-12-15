"""Test every entity of each diagnostics file against its expected output.

See tests/diagnostics/README.md.
"""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion
from syrupy.data import SnapshotCollections

# Snapshots match one Home Assistant version: the one pinned in
# requirements_test.txt. The job for the minimum supported version uses the
# older test package, so these tests only run in the main job.
pytest.importorskip("pytest_homeassistant")

from pytest_homeassistant.common import snapshot_platform  # noqa: E402
from pytest_homeassistant.syrupy import HomeAssistantSnapshotExtension  # noqa: E402

FOLDER = Path(__file__).parent / "diagnostics"
SCENARIOS = ["zappi1"]
# Switches only exist for Libbi, and no scenario has a Libbi yet.
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SELECT, Platform.NUMBER]


class ScenarioExtension(HomeAssistantSnapshotExtension):
    """Store the expected output next to the diagnostics file: <name>.ambr."""

    @classmethod
    def dirname(cls, *, test_location):
        return str(FOLDER)

    @classmethod
    def get_file_basename(cls, *, test_location, index):
        # The test id is test_entities[<platform>-<scenario>].
        return test_location.testname.split("-", 1)[1].rstrip("]")

    def discover_snapshots(self, *, test_location, ignore_extensions=None):
        # Take only the .ambr files of the folder. By default syrupy takes every
        # file in it (the .json inputs, the README) for expected output, and
        # --snapshot-update deletes them.
        collections = SnapshotCollections()
        for path in sorted(FOLDER.glob("*.ambr")):
            collections.add(self.read_snapshot_collection(snapshot_location=str(path)))
        return collections

    @classmethod
    def discovery_dirname(cls, *, test_location):
        return str(FOLDER)


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_myenergi")
@pytest.mark.parametrize("site", SCENARIOS)
@pytest.mark.parametrize("platform", PLATFORMS)
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    platform: Platform,
    site: str,
) -> None:
    """Each entity matches the expected output stored next to its diagnostics file."""
    with patch("custom_components.myenergi.PLATFORMS", [platform]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    await snapshot_platform(
        hass,
        entity_registry,
        snapshot.use_extension(ScenarioExtension),
        mock_config_entry.entry_id,
    )

    # syrupy does not report entries in the file for entities that no longer
    # exist, so check that here: an entity that disappears is a change users see.
    # The file does not exist yet while it is being created.
    expected_file = FOLDER / f"{site}.ambr"
    if not expected_file.exists():
        return
    stored = {
        match.group(1)
        for match in re.finditer(
            rf"^# name: test_entities\[{platform}-{site}\]\[(.+)-(?:entry|state)\]$",
            expected_file.read_text(),
            re.MULTILINE,
        )
    }
    shown = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    }
    assert stored == shown
