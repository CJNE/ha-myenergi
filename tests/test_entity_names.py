"""Test how myenergi entities are named."""

from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import create_mock_myenergi_config_entry
from . import get_entity_id
from . import setup_mock_myenergi_config_entry

TEST_ZAPPI_SELECT_CHARGE_MODE = ("select", "77889900ab-16042300-charge_mode")
TEST_HUB_SENSOR_POWER_GRID = ("sensor", "77889900ab-hub-test_username-power_grid")


async def test_friendly_name_is_device_name_plus_entity_name(
    hass: HomeAssistant,
) -> None:
    """Friendly names show the device name once, followed by the entity name."""
    await setup_mock_myenergi_config_entry(hass)

    zappi_state = hass.states.get(get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE))
    hub_state = hass.states.get(get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID))

    assert zappi_state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charge Mode"
    assert hub_state.attributes[ATTR_FRIENDLY_NAME] == "Test Site Power grid"


async def test_new_entity_id_does_not_repeat_device_name(
    hass: HomeAssistant,
) -> None:
    """A new install gets an entity_id with the device name only once."""
    await setup_mock_myenergi_config_entry(hass)

    entity_id = get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)

    assert entity_id == "select.test_zappi_1_charge_mode"


async def test_existing_entity_id_is_kept(hass: HomeAssistant) -> None:
    """An entity_id from an older version survives the naming change."""
    config_entry = create_mock_myenergi_config_entry(hass)
    er.async_get(hass).async_get_or_create(
        "select",
        DOMAIN,
        TEST_ZAPPI_SELECT_CHARGE_MODE[1],
        suggested_object_id="myenergi_test_zappi_1_charge_mode",
        config_entry=config_entry,
    )

    await setup_mock_myenergi_config_entry(hass, config_entry=config_entry)

    entity_id = get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)
    assert entity_id == "select.myenergi_test_zappi_1_charge_mode"
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charge Mode"
