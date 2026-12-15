"""Test every entity of each diagnostics file against its expected output.

See tests/diagnostics/README.md.
"""

from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion
from syrupy.data import SnapshotCollections
from syrupy.extensions.amber import AmberSnapshotExtension

# The job for the minimum supported Home Assistant version uses an older test
# package without the fixtures used here, so these tests only run in the main job.
pytest.importorskip("pytest_homeassistant")

FOLDER = Path(__file__).parent / "diagnostics"
SNAPSHOTS = FOLDER / "snapshots"
SCENARIOS = sorted(path.stem for path in FOLDER.glob("*.json"))


class ScenarioExtension(AmberSnapshotExtension):
    """Store the expected output in diagnostics/snapshots/<name>.ambr."""

    @classmethod
    def dirname(cls, *, test_location):
        return str(SNAPSHOTS)

    @classmethod
    def get_file_basename(cls, *, test_location, index):
        # The test id is test_entities[<scenario>].
        return test_location.testname.split("[", 1)[1].rstrip("]")

    def discover_snapshots(self, *, test_location, ignore_extensions=None):
        # Take only the .ambr files of the snapshots folder, so nothing else can
        # be taken for expected output and deleted by --snapshot-update.
        collections = SnapshotCollections()
        for path in sorted(SNAPSHOTS.glob("*.ambr")):
            collections.add(self.read_snapshot_collection(snapshot_location=str(path)))
        return collections

    @classmethod
    def discovery_dirname(cls, *, test_location):
        return str(SNAPSHOTS)


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_myenergi")
@pytest.mark.parametrize("site", SCENARIOS)
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    site: str,
) -> None:
    """Each device's entities match the expected output next to the diagnostics file.

    One row per entity: unique_id | platform | device class | unit | state class
    | category | state.
    """
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    devices: dict[str, list[str]] = {}
    for entry in er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    ):
        device = device_registry.async_get(entry.device_id)
        state = hass.states.get(entry.entity_id)
        columns = [
            entry.unique_id.removeprefix(f"{mock_config_entry.entry_id}-"),
            entry.domain,
            entry.device_class or entry.original_device_class,
            state.attributes.get("unit_of_measurement"),
            state.attributes.get("state_class"),
            entry.entity_category,
            state.state,
        ]
        devices.setdefault(device.name, []).append(
            " | ".join(
                "" if c is None else str(getattr(c, "value", c)) for c in columns
            )
        )
    for rows in devices.values():
        rows.sort()

    assert dict(sorted(devices.items())) == snapshot(extension_class=ScenarioExtension)
