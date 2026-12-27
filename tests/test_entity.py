"""Test how myenergi entities are named, and the polls that follow a command."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.icon import async_get_icons
from homeassistant.helpers.translation import async_get_translations
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import next_poll
from . import set_up_with_app_login
from . import tariff_state
from . import unique_ids
from .account_api import AccountApi
from .const import MOCK_APP_CONFIG
from .hub_api import HubApi

TEST_ZAPPI_SELECT_CHARGE_MODE = ("select", "77889900ab-10000021-charge_mode")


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


async def test_tariff_sensor_names(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """Tariff sensors are named after the tariff device: site name, tariff, what."""
    await set_up_with_app_login(hass)

    names = {
        key: tariff_state(hass, key).attributes[ATTR_FRIENDLY_NAME]
        for key in (
            "energy_supplier",
            "energy_tariff",
            "import_price",
            "next_price",
            "lowest_price_today",
            "highest_price_today",
            "average_price_today",
        )
    }

    assert names == {
        "energy_supplier": "Test Site electricity tariff Energy supplier",
        "energy_tariff": "Test Site electricity tariff Energy tariff",
        "import_price": "Test Site electricity tariff Import price",
        "next_price": "Test Site electricity tariff Next import price",
        "lowest_price_today": "Test Site electricity tariff Lowest import price today",
        "highest_price_today": "Test Site electricity tariff Highest import price today",
        "average_price_today": "Test Site electricity tariff Average import price today",
    }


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


@pytest.mark.usefixtures("init_integration")
async def test_every_icon_belongs_to_a_named_entity(hass: HomeAssistant) -> None:
    """A key in icons.json is spelled like the one in en.json, or no icon shows."""
    icons = (await async_get_icons(hass, "entity", [DOMAIN]))[DOMAIN]
    names = await async_get_translations(hass, "en", "entity", [DOMAIN])

    without_name = [
        f"{platform}.{key}"
        for platform, keys in icons.items()
        for key in keys
        if f"component.{DOMAIN}.entity.{platform}.{key}.name" not in names
    ]

    assert icons
    assert without_name == []


@pytest.mark.parametrize("language", ["de", "fr", "it"])
async def test_names_are_english_where_a_language_lacks_them(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    language: str,
) -> None:
    """Names and entity IDs are complete in a language without entity names."""
    hass.config.language = language

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entries = er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )
    names = {entry.entity_id: entry.original_name for entry in entries}
    assert None not in names.values()
    assert names["sensor.test_zappi_1_ct4_grid_power"] == "CT4 grid power"
    assert names["select.test_zappi_1_charging_mode"] == "Charging mode"


# With the values that the fake account sends for them
NEED_APP_LOGIN = {
    ("number", "77889900ab-10000041-Charge-Target"): "70",
    ("sensor", "77889900ab-10000041-charge_target"): "12.88",
    ("switch", "77889900ab-10000041-charge_from_grid"): "on",
}


@pytest.mark.parametrize("site", ["libbi1"])
async def test_new_install_without_app_login_lacks_what_needs_it(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """A Libbi gets no entities that can never have a value."""
    without = {unique_id for _, unique_id in NEED_APP_LOGIN}
    assert without.isdisjoint(unique_ids(hass, init_integration))


@pytest.mark.parametrize("site", ["libbi1"])
async def test_app_login_adds_what_needs_it(
    hass: HomeAssistant, init_integration: ConfigEntry, account_api: AccountApi
) -> None:
    """The entities appear with their value once the user adds the app login."""
    hass.config_entries.async_update_entry(init_integration, data=MOCK_APP_CONFIG)
    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    states = {
        (platform, unique_id): hass.states.get(
            get_entity_id(hass, platform, unique_id)
        ).state
        for platform, unique_id in NEED_APP_LOGIN
    }
    assert states == NEED_APP_LOGIN
