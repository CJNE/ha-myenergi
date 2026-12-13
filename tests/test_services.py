"""Test myenergi actions."""

from unittest.mock import MagicMock

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from . import get_entity_id

TEST_ZAPPI_SELECT_CHARGE_MODE = ("select", "77889900ab-16042300-charge_mode")
TEST_EDDI_SELECT_OP_MODE = ("select", "77889900ab-10088800-operating_mode")


@pytest.mark.usefixtures("init_integration")
async def test_boost(hass: HomeAssistant, mock_zappi_start_boost: MagicMock) -> None:
    """The boost action starts a Zappi boost for the given kWh."""

    assert mock_zappi_start_boost.call_count == 0
    await hass.services.async_call(
        "myenergi",
        "myenergi_boost",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE),
            "amount": "44",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_zappi_start_boost.call_count == 1
    mock_zappi_start_boost.assert_called_with(44.0)


@pytest.mark.usefixtures("init_integration")
async def test_smart_boost(
    hass: HomeAssistant, mock_zappi_start_smart_boost: MagicMock
) -> None:
    """The smart boost action sends the kWh and the finish time as HHMM."""

    assert mock_zappi_start_smart_boost.call_count == 0
    await hass.services.async_call(
        "myenergi",
        "myenergi_smart_boost",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE),
            "amount": "11",
            "when": "12:13:14",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_zappi_start_smart_boost.call_count == 1
    mock_zappi_start_smart_boost.assert_called_with(11.0, "1213")


@pytest.mark.usefixtures("init_integration")
async def test_eddi_boost(
    hass: HomeAssistant, mock_eddi_manual_boost: MagicMock
) -> None:
    """The Eddi boost action boosts the chosen heater for the given minutes."""

    assert mock_eddi_manual_boost.call_count == 0
    await hass.services.async_call(
        "myenergi",
        "myenergi_eddi_boost",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_EDDI_SELECT_OP_MODE),
            "target": "Heater 1",
            "time": 44,
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_eddi_manual_boost.call_count == 1
    mock_eddi_manual_boost.assert_called_with("Heater 1", 44.0)


@pytest.mark.usefixtures("init_integration")
async def test_stop_boost(
    hass: HomeAssistant, mock_zappi_stop_boost: MagicMock
) -> None:
    """The stop boost action stops the Zappi boost."""

    assert mock_zappi_stop_boost.call_count == 0
    await hass.services.async_call(
        "myenergi",
        "myenergi_stop_boost",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE),
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_zappi_stop_boost.call_count == 1


@pytest.mark.usefixtures("init_integration")
async def test_unlock(hass: HomeAssistant, mock_zappi_unlock: MagicMock) -> None:
    """The unlock action unlocks the Zappi."""

    assert mock_zappi_unlock.call_count == 0
    await hass.services.async_call(
        "myenergi",
        "myenergi_unlock",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE),
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    assert mock_zappi_unlock.call_count == 1
