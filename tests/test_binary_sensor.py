"""Test myenergi binary sensors: the registry entry and state of each one."""

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF
from homeassistant.const import STATE_ON
from homeassistant.const import EntityCategory
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from . import get_entity_id
from . import snapshot_entities

ZAPPI = 10000021


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """Every binary sensor entity of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.BINARY_SENSOR
    )


async def test_zappi_manual_boost(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """The "Boosting Manual" binary sensor follows the Zappi's `bsm` field."""
    entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-bsm")
    assert hass.states.get(entity_id).state == STATE_OFF

    await set_device_field(ZAPPI, "bsm", 1)
    assert hass.states.get(entity_id).state == STATE_ON


@pytest.mark.parametrize("flag", ["bss", "bst"])
async def test_zappi_smart_and_timed_boost(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field, flag: str
) -> None:
    """The "Smart boost" and "Timed boost" binary sensors follow their flag."""
    entity_id = get_entity_id(hass, "binary_sensor", f"77889900ab-{ZAPPI}-{flag}")

    await set_device_field(ZAPPI, flag, 0)
    assert hass.states.get(entity_id).state == STATE_OFF

    await set_device_field(ZAPPI, flag, 1)
    assert hass.states.get(entity_id).state == STATE_ON


async def test_update_available_is_diagnostic(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """ "Update available" is a diagnostic entity."""
    entity_id = get_entity_id(
        hass, "binary_sensor", f"77889900ab-{ZAPPI}-update_available"
    )
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.entity_category is EntityCategory.DIAGNOSTIC
