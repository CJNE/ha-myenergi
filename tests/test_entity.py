"""Test how myenergi entities are named."""

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import set_up_with_app_login
from . import tariff_state
from .account_api import AccountApi

TEST_ZAPPI_SELECT_CHARGE_MODE = ("select", "77889900ab-10000021-charge_mode")
TEST_HUB_SENSOR_POWER_GRID = ("sensor", "77889900ab-hub-test_username-power_grid")


@pytest.mark.usefixtures("init_integration")
async def test_friendly_name_is_device_name_plus_entity_name(
    hass: HomeAssistant,
) -> None:
    """Friendly names show the device name once, followed by the entity name."""
    zappi_state = hass.states.get(get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE))
    hub_state = hass.states.get(get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID))

    assert zappi_state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charge Mode"
    assert hub_state.attributes[ATTR_FRIENDLY_NAME] == "Test Site Grid power"


@pytest.mark.usefixtures("init_integration")
async def test_new_entity_id_does_not_repeat_device_name(
    hass: HomeAssistant,
) -> None:
    """A new install gets an entity_id with the device name only once."""
    entity_id = get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)

    assert entity_id == "select.test_zappi_1_charge_mode"


@pytest.mark.usefixtures("mock_myenergi")
async def test_existing_entity_id_is_kept(
    hass: HomeAssistant, mock_config_entry: ConfigEntry
) -> None:
    """An entity_id from an older version survives the naming change."""
    er.async_get(hass).async_get_or_create(
        "select",
        DOMAIN,
        TEST_ZAPPI_SELECT_CHARGE_MODE[1],
        suggested_object_id="myenergi_test_zappi_1_charge_mode",
        config_entry=mock_config_entry,
    )

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entity_id = get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)
    assert entity_id == "select.myenergi_test_zappi_1_charge_mode"
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charge Mode"


@pytest.mark.parametrize("site", ["libbi1"])
async def test_switch_needs_app_login(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Without the app login, charge from grid cannot be set, and the user is told."""
    entity_id = get_entity_id(hass, "switch", "77889900ab-10000041-charge_from_grid")

    with pytest.raises(ServiceValidationError, match="myenergi app login"):
        await hass.services.async_call(
            "switch", "turn_on", {ATTR_ENTITY_ID: entity_id}, blocking=True
        )


async def test_tariff_sensor_names(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """Tariff sensors are named like the other hub sensors: site name, then what."""
    await set_up_with_app_login(hass)

    names = {
        key: tariff_state(hass, key).attributes[ATTR_FRIENDLY_NAME]
        for key in ("energy_supplier", "energy_tariff", "import_price")
    }

    assert names == {
        "energy_supplier": "Test Site Energy supplier",
        "energy_tariff": "Test Site Energy tariff",
        "import_price": "Test Site Import price",
    }


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_sensor_name_is_written_out(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The Libbi battery level is "State of charge", without an abbreviation."""
    entry = er.async_get(hass).async_get(
        get_entity_id(hass, "sensor", "77889900ab-10000041-state_of_charge")
    )

    assert entry.original_name == "State of charge"


@pytest.mark.parametrize(
    ("key", "name"),
    [
        ("hub-test_username-power_grid", "Grid power"),
        ("hub-test_username-voltage_grid", "Grid voltage"),
        ("hub-test_username-frequency_grid", "Grid frequency"),
        ("hub-test_username-power_import", "Grid import power"),
        ("hub-test_username-power_export", "Grid export power"),
        ("hub-test_username-consumption_home", "Home power"),
        ("hub-test_username-power_generation", "Solar generation power"),
        ("hub-test_username-energy_generated", "Solar generation energy today"),
        ("10000021-charge_added", "Charge added session"),
        ("10000021-ct_internal_load", "Internal load energy today"),
        ("10000021-power-ct_internal_load", "Internal load power"),
        ("10000021-ct1.power", "CT1 internal load power"),
        ("10000001-ct2.power", "CT2 power"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_sensor_names(hass: HomeAssistant, key: str, name: str) -> None:
    """Sensors have plain English names; an unused clamp is not called "None"."""
    entry = er.async_get(hass).async_get(
        get_entity_id(hass, "sensor", f"77889900ab-{key}")
    )

    assert entry.original_name == name
