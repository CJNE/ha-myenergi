"""Test myenergi sensors."""

import pytest
from homeassistant.core import HomeAssistant

from . import get_entity_id

TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_grid",
)
TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_export",
)
TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_import",
)
TEST_EDDI_SENSOR_TEMP_1_ENTITY_ID = ("sensor", "77889900ab-10088800-temp_1")
TEST_EDDI_SENSOR_TEMP_2_ENTITY_ID = ("sensor", "77889900ab-10088800-temp_2")


@pytest.mark.usefixtures("init_integration")
async def test_sensor(hass: HomeAssistant) -> None:
    """The hub grid power sensor shows the grid reading."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "4429"


@pytest.mark.usefixtures("init_integration")
async def test_sensor_power_import(hass: HomeAssistant) -> None:
    """While importing, grid import equals grid power and export is 0."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    entity_state_import = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID)
    )
    entity_state_export = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID)
    )
    assert entity_state
    assert entity_state_import
    assert entity_state_export
    assert entity_state.state == "4429"
    assert entity_state_import.state == "4429"
    assert entity_state_export.state == "0"


@pytest.mark.parametrize("site", ["client_exporting"])
@pytest.mark.usefixtures("init_integration")
async def test_sensor_power_export(hass: HomeAssistant) -> None:
    """While exporting, export is the positive grid power and import is 0."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    entity_state_import = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID)
    )
    entity_state_export = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID)
    )
    assert entity_state
    assert entity_state_import
    assert entity_state_export
    assert entity_state.state == "-1234"
    assert entity_state_import.state == "0"
    assert entity_state_export.state == "1234"


@pytest.mark.usefixtures("init_integration")
async def test_eddi_temp_sensor(hass: HomeAssistant) -> None:
    """The Eddi shows tank 1 temperature from tp1."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_SENSOR_TEMP_1_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "49"


@pytest.mark.usefixtures("init_integration")
async def test_eddi_temp_sensor_2(hass: HomeAssistant) -> None:
    """The Eddi shows tank 2 temperature from tp2."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_SENSOR_TEMP_2_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "54"
