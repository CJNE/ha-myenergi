"""Test how myenergi entities are named, and the polls that follow a command."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import next_poll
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

    assert zappi_state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charging mode"
    assert hub_state.attributes[ATTR_FRIENDLY_NAME] == "Test Site Grid power"


@pytest.mark.usefixtures("init_integration")
async def test_new_entity_id_does_not_repeat_device_name(
    hass: HomeAssistant,
) -> None:
    """A new install gets an entity_id with the device name only once."""
    entity_id = get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)

    assert entity_id == "select.test_zappi_1_charging_mode"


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
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charging mode"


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
    """Tariff sensors are named after the account device: site name, account, what."""
    await set_up_with_app_login(hass)

    names = {
        key: tariff_state(hass, key).attributes[ATTR_FRIENDLY_NAME]
        for key in ("energy_supplier", "energy_tariff", "import_price")
    }

    assert names == {
        "energy_supplier": "Test Site account Energy supplier",
        "energy_tariff": "Test Site account Energy tariff",
        "import_price": "Test Site account Import price",
    }


@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.parametrize(
    ("key", "name"),
    [
        ("state_of_charge", "State of charge"),
        ("grid_import", "Grid import energy today"),
        ("grid_export", "Grid export energy today"),
        ("battery_charge", "Battery charge energy today"),
        ("battery_discharge", "Battery discharge energy today"),
        ("charge_target", "Charge target energy"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_libbi_sensor_names(hass: HomeAssistant, key: str, name: str) -> None:
    """Libbi counters say what they count, in which direction and over what period."""
    entry = er.async_get(hass).async_get(
        get_entity_id(hass, "sensor", f"77889900ab-10000041-{key}")
    )

    assert entry.original_name == name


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
        ("hub-test_username-power_charging", "Total charging power"),
        ("hub-test_username-energy_imported", "Grid import energy today"),
        ("hub-test_username-energy_exported", "Grid export energy today"),
        ("hub-test_username-energy_green", "Green energy today"),
        ("hub-test_username-firmware_version", "Firmware"),
        ("hub-test_username-serial_number", "Serial number"),
        ("10000021-charge_added", "Charge added session"),
        ("10000021-energy_total", "Consumed energy today"),
        ("10000021-ct_grid", "Grid net energy today"),
        ("10000021-ct_internal_load", "Internal load energy today"),
        ("10000021-power-ct_internal_load", "Internal load power"),
        ("10000021-ct1.power", "CT1 internal load power"),
        ("10000001-ct2.power", "CT2 power"),
        ("10000001-consumed_session", "Consumed energy session"),
        ("10000001-active_heater", "Active heater"),
        ("10000002-temp_1", "Tank 2 temperature"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_sensor_names(hass: HomeAssistant, key: str, name: str) -> None:
    """Sensors have plain English names; an unused clamp is not called "None"."""
    entry = er.async_get(hass).async_get(
        get_entity_id(hass, "sensor", f"77889900ab-{key}")
    )

    assert entry.original_name == name


async def _select_charge_mode(hass: HomeAssistant, option: str) -> None:
    """Choose a charge mode for Test Zappi 1."""
    entity_id = get_entity_id(hass, "select", "77889900ab-10000021-charge_mode")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": option},
        blocking=True,
    )


async def test_polls_again_after_a_command(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """A command is followed by a poll after 5, 10 and 15 seconds."""
    with patch("pymyenergi.connection.Connection.get", return_value={}):
        await _select_charge_mode(hass, "Fast")

    with patch("pymyenergi.client.MyenergiClient.refresh") as refresh:
        await next_poll(hass, freezer, timedelta(seconds=4))
        assert refresh.await_count == 1

        await next_poll(hass, freezer, timedelta(seconds=4))
        assert refresh.await_count == 2

        await next_poll(hass, freezer, timedelta(seconds=4))
        assert refresh.await_count == 3

        await next_poll(hass, freezer, timedelta(seconds=20))
        assert refresh.await_count == 3


async def test_new_command_replaces_the_pending_polls(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """Only the polls of the latest command run, counted from that command."""
    with (
        patch("pymyenergi.connection.Connection.get", return_value={}),
        patch("pymyenergi.client.MyenergiClient.refresh") as refresh,
    ):
        await _select_charge_mode(hass, "Fast")
        await next_poll(hass, freezer, timedelta(seconds=2))  # 3 s
        await _select_charge_mode(hass, "Eco")

        # 5 s: the first poll of the first command was due now
        await next_poll(hass, freezer, timedelta(seconds=1))
        assert refresh.await_count == 0

        await next_poll(hass, freezer, timedelta(seconds=2))  # 8 s
        assert refresh.await_count == 1

        await next_poll(hass, freezer, timedelta(seconds=4))  # 13 s
        assert refresh.await_count == 2

        await next_poll(hass, freezer, timedelta(seconds=4))  # 18 s
        assert refresh.await_count == 3

        await next_poll(hass, freezer, timedelta(seconds=20))
        assert refresh.await_count == 3


async def test_no_extra_poll_after_a_failed_command(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """A command that did not reach the cloud changes nothing to poll for."""
    with (
        patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException()),
        pytest.raises(HomeAssistantError),
    ):
        await _select_charge_mode(hass, "Fast")

    with patch("pymyenergi.client.MyenergiClient.refresh") as refresh:
        await next_poll(hass, freezer, timedelta(seconds=20))

    assert refresh.await_count == 0


async def test_unload_cancels_the_polls_after_a_command(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """An entry that is unloaded right after a command does not poll."""
    with patch("pymyenergi.connection.Connection.get", return_value={}):
        await _select_charge_mode(hass, "Fast")
    assert await hass.config_entries.async_unload(init_integration.entry_id)

    with patch("pymyenergi.client.MyenergiClient.refresh") as refresh:
        await next_poll(hass, freezer, timedelta(seconds=20))

    assert refresh.await_count == 0


@pytest.mark.parametrize(
    ("site", "domain", "key", "name"),
    [
        ("eddi2_harvi2_zappi2", "select", "10000021-charge_mode", "Charging mode"),
        (
            "eddi2_harvi2_zappi2",
            "select",
            "10000021-phase_setting_select",
            "Phase switching",
        ),
        ("eddi2_harvi2_zappi2", "select", "10000001-operating_mode", "Operating mode"),
        (
            "eddi2_harvi2_zappi2",
            "number",
            "10000021-minimum_green_level",
            "Minimum green level",
        ),
        (
            "eddi2_harvi2_zappi2",
            "number",
            "10000021-device_priority",
            "Device priority",
        ),
        (
            "eddi2_harvi2_zappi2",
            "number",
            "10000001-heater_priority",
            "Heater priority",
        ),
        ("eddi2_harvi2_zappi2", "binary_sensor", "10000021-bsm", "Manual boost"),
        ("libbi1", "switch", "10000041-charge_from_grid", "Charging from the grid"),
        (
            "eddi2_harvi2_zappi2",
            "binary_sensor",
            "10000021-charge_when_locked",
            "Charge when locked",
        ),
        (
            "eddi2_harvi2_zappi2",
            "binary_sensor",
            "10000021-lock_when_pluggedin",
            "Lock when plugged in",
        ),
        (
            "eddi2_harvi2_zappi2",
            "binary_sensor",
            "10000021-lock_when_unplugged",
            "Lock when unplugged",
        ),
        ("libbi1", "select", "10000041-operating_mode", "Operating mode"),
        ("libbi1", "number", "10000041-Charge-Target", "Charge target"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_control_and_binary_sensor_names(
    hass: HomeAssistant, domain: str, key: str, name: str
) -> None:
    """Only the first word has a capital, and no name contains a unit."""
    entry = er.async_get(hass).async_get(
        get_entity_id(hass, domain, f"77889900ab-{key}")
    )

    assert entry.original_name == name
