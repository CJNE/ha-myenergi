"""Test myenergi binary sensors: the registry entry and state of each one."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from . import snapshot_entities


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    entity_registry_enabled_by_default: None,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """Every binary sensor entity of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.BINARY_SENSOR
    )
