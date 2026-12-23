"""Test how myenergi entities are named, and the polls that follow a command."""

import copy
from collections.abc import Iterator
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

from . import find_device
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

    assert zappi_state.attributes[ATTR_FRIENDLY_NAME] == "Test Zappi 1 Charge Mode"
    assert hub_state.attributes[ATTR_FRIENDLY_NAME] == "Test Site Power grid"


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


ZAPPI_SERIAL = 10000021


@pytest.fixture
def cloud(init_integration: ConfigEntry, site_data: dict) -> Iterator[Cloud]:
    """Fake what the cloud reports, apart from what the library remembers.

    pymyenergi writes a new value into its own data when it sends a command, so
    each poll gets a fresh copy of what the cloud really has.
    """
    fake = Cloud(site_data)

    async def fetch_data(_client):
        return fake.reply()

    with (
        patch("pymyenergi.client.MyenergiClient.fetch_data", new=fetch_data),
        patch("pymyenergi.connection.Connection.get", return_value={}),
    ):
        yield fake


class Cloud:
    """The site the cloud reports, and how often it was asked."""

    def __init__(self, site_data: dict) -> None:
        self.data = copy.deepcopy(site_data)
        self.polls = 0
        self.error: Exception | None = None

    def reply(self) -> dict:
        self.polls += 1
        if self.error:
            raise self.error
        return copy.deepcopy(self.data)

    def set_zappi(self, field: str, value: int) -> None:
        find_device(self.data, "zappi", ZAPPI_SERIAL)[field] = value


async def _select_charge_mode(hass: HomeAssistant, option: str) -> None:
    """Choose a charge mode for Test Zappi 1, which starts on Eco+."""
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)}
        | {"option": option},
        blocking=True,
    )


async def _wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, times=1) -> None:
    """Let five seconds pass, this many times."""
    for _ in range(times):
        await next_poll(hass, freezer, timedelta(seconds=4))


async def test_polls_every_five_seconds_until_the_change_shows(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """Polling stops at the first poll that reports the requested mode."""
    await _select_charge_mode(hass, "Fast")

    await _wait(hass, freezer)
    assert cloud.polls == 1
    cloud.set_zappi("zmo", 1)
    await _wait(hass, freezer, 5)

    assert cloud.polls == 2


async def test_polls_at_most_five_times_after_a_command(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """A change that never shows is left to the regular polls."""
    await _select_charge_mode(hass, "Fast")

    await _wait(hass, freezer, 8)

    assert cloud.polls == 5


async def test_failed_poll_does_not_count_as_the_change(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """The library's own copy of the new value proves nothing."""
    await _select_charge_mode(hass, "Fast")
    cloud.error = TimeoutException()
    await _wait(hass, freezer)

    cloud.error = None
    await _wait(hass, freezer)

    assert cloud.polls == 2


async def test_polls_until_every_command_shows(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """A second command does not stop the wait for the first."""
    await _select_charge_mode(hass, "Fast")
    await hass.services.async_call(
        "number",
        "set_value",
        {
            ATTR_ENTITY_ID: get_entity_id(
                hass, "number", "77889900ab-10000021-minimum_green_level"
            ),
            "value": 42,
        },
        blocking=True,
    )

    cloud.set_zappi("mgl", 42)
    await _wait(hass, freezer)
    cloud.set_zappi("zmo", 1)
    await _wait(hass, freezer, 5)

    assert cloud.polls == 2


async def test_action_without_a_value_to_check_is_polled_five_times(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """Nothing in the reply shows that stopping a boost worked."""
    await hass.services.async_call(
        DOMAIN,
        "myenergi_stop_boost",
        {ATTR_ENTITY_ID: get_entity_id(hass, *TEST_ZAPPI_SELECT_CHARGE_MODE)},
        blocking=True,
    )

    await _wait(hass, freezer, 8)

    assert cloud.polls == 5


async def test_no_extra_poll_after_a_failed_command(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cloud: Cloud
) -> None:
    """A command that did not reach the cloud changes nothing to poll for."""
    with (
        patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException()),
        pytest.raises(HomeAssistantError),
    ):
        await _select_charge_mode(hass, "Fast")

    await _wait(hass, freezer, 4)

    assert cloud.polls == 0


async def test_unload_cancels_the_polls_after_a_command(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    cloud: Cloud,
) -> None:
    """An entry that is unloaded right after a command does not poll."""
    await _select_charge_mode(hass, "Fast")
    assert await hass.config_entries.async_unload(init_integration.entry_id)

    await _wait(hass, freezer, 4)

    assert cloud.polls == 0
