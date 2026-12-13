"""Test myenergi numbers."""

from unittest.mock import MagicMock

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from . import get_entity_id

TEST_ZAPPI_NUMBER_GREEN_LEVEL = ("number", "77889900ab-16042300-minimum_green_level")
TEST_EDDI_NUMBER_HEATER_PRIORITY = ("number", "77889900ab-10088800-heater_priority")
TEST_EDDI_NUMBER_DEVICE_PRIORITY = ("number", "77889900ab-10088800-device_priority")


@pytest.mark.usefixtures("init_integration")
async def test_number(hass: HomeAssistant, mock_zappi_set_green: MagicMock) -> None:
    """Setting the Zappi minimum green level sends the new level."""

    entity_state = hass.states.get(get_entity_id(hass, *TEST_ZAPPI_NUMBER_GREEN_LEVEL))
    assert entity_state
    assert entity_state.state == "50"
    assert mock_zappi_set_green.call_count == 0
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_NUMBER_GREEN_LEVEL),
            "value": "58",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_zappi_set_green.call_count == 1
    mock_zappi_set_green.assert_called_with(58)


@pytest.mark.usefixtures("init_integration")
async def test_heater_priority(
    hass: HomeAssistant, mock_eddi_heater: MagicMock
) -> None:
    """Setting Eddi heater priority 2 asks for heater2."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_NUMBER_HEATER_PRIORITY)
    )
    assert entity_state
    assert entity_state.state == "1"
    assert mock_eddi_heater.call_count == 0
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_EDDI_NUMBER_HEATER_PRIORITY),
            "value": "2",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_eddi_heater.call_count == 1
    mock_eddi_heater.assert_called_with("heater2")


@pytest.mark.usefixtures("init_integration")
async def test_device_priority(
    hass: HomeAssistant, mock_eddi_device: MagicMock
) -> None:
    """Setting the Eddi device priority sends the new priority."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_NUMBER_DEVICE_PRIORITY)
    )
    assert entity_state
    assert entity_state.state == "2"
    assert mock_eddi_device.call_count == 0
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_EDDI_NUMBER_DEVICE_PRIORITY),
            "value": "3",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_eddi_device.call_count == 1
    mock_eddi_device.assert_called_with(3)
