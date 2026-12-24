"""Test the myenergi actions (services).

Device actions (boost, stop boost, unlock) target a device's select entity.
Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new action, add a row.

The tariff actions (set_tariff_prices, set_energy_tariff) change the account
tariff, which entries with an app login read and write through the myenergi
account API. The `account_api` fixture fakes that API (tests/account_api.py),
so each test sets up an entry and calls the action as a user does, and checks
what was written and what the tariff sensors show afterwards.
"""

from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from botocore.exceptions import EndpointConnectionError
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.myenergi.const import DOMAIN
from custom_components.myenergi.services import SERVICE_SET_ENERGY_TARIFF
from custom_components.myenergi.services import SERVICE_SET_TARIFF_PRICES

from . import COMMAND_ERRORS
from . import MOCK_APP_CONFIG
from . import MockConfigEntry
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id
from . import set_up_with_app_login
from . import tariff_state
from .account_api import LOCATION
from .account_api import OCTOPUS_GO
from .account_api import AccountApi

HOME_SETTINGS = (
    "airSourceHeatPump",
    "groundSourceHeatPump",
    "electricStorageHeating",
    "solarPanels",
    "windTurbine",
    "hydroelectric",
    "otherElectricHeating",
    "otherGeneration",
    "tariffExpirationDate",
)

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


ACTIONS = [
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_boost",
        {"amount": "44"},
        "pymyenergi.zappi.Zappi.start_boost",
        (44.0,),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_smart_boost",
        {"amount": "11", "when": "12:13:14"},
        "pymyenergi.zappi.Zappi.start_smart_boost",
        (11.0, "1213"),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_stop_boost",
        {},
        "pymyenergi.zappi.Zappi.stop_boost",
        (),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_unlock",
        {},
        "pymyenergi.zappi.Zappi.unlock",
        (),
    ),
    (
        EDDIS,
        "operating_mode",
        "myenergi_eddi_boost",
        {"target": "Heater 1", "time": 44},
        "pymyenergi.eddi.Eddi.manual_boost",
        ("Heater 1", 44.0),
    ),
]


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serial", "select", "action", "data", "target", "arguments"),
    [
        pytest.param(
            serial, select, action, data, target, arguments, id=f"{serial}-{action}"
        )
        for serials, select, action, data, target, arguments in ACTIONS
        for serial in serials
    ],
)
async def test_action_sends_command(
    hass: HomeAssistant,
    serial: int,
    select: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """A myenergi action sends its command to the targeted device only."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{select}")
    await assert_command_reaches_device(
        hass,
        target,
        serial,
        arguments,
        lambda: hass.services.async_call(
            DOMAIN,
            action,
            {ATTR_ENTITY_ID: entity_id, **data},
            blocking=True,
        ),
    )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "data", "target"),
    [
        (action, data, target)
        for serials, _, action, data, target, _ in ACTIONS
        if serials is ZAPPIS
    ],
)
async def test_action_on_a_whole_zappi_sends_one_command(
    hass: HomeAssistant, action: str, data: dict, target: str
) -> None:
    """A Zappi has two selects, but an action on the device is sent once each time."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPIS[0]}-charge_mode")
    device_id = er.async_get(hass).async_get(entity_id).device_id

    with patch(target, autospec=True) as sent:
        for times in (1, 2):
            await hass.services.async_call(
                DOMAIN, action, {"device_id": device_id, **data}, blocking=True
            )
            assert sent.call_count == times


@pytest.mark.usefixtures("zappi_3", "init_integration")
@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("myenergi_boost", {"amount": 5}),
        ("myenergi_smart_boost", {"amount": 5, "when": "07:00"}),
        ("myenergi_stop_boost", {}),
    ],
)
async def test_boost_actions_on_a_zappi_3_say_they_cannot_run(
    hass: HomeAssistant, action: str, data: dict
) -> None:
    """A boost action the Zappi 3 would ignore is an error, and sends nothing."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPIS[0]}-charge_mode")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError, match="Zappi 3"),
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("select", "action", "data", "message"),
    [
        pytest.param(
            "10000001-operating_mode",
            "myenergi_boost",
            {"amount": 5},
            "This device does not support this action",
            id="zappi-boost-on-eddi",
        ),
        pytest.param(
            "10000021-charge_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": 10},
            "This device does not support this action",
            id="eddi-boost-on-zappi",
        ),
        pytest.param(
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 3", "time": 10},
            "Unknown boost target Heater 3. Use Heater 1, Heater 2, Relay 1 or Relay 2",
            id="unknown-eddi-target",
        ),
    ],
)
async def test_action_that_cannot_run(
    hass: HomeAssistant, select: str, action: str, data: dict, message: str
) -> None:
    """An action that cannot work says why and sends nothing."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{select}")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError) as raised,
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    assert str(raised.value) == message
    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize("mode", ["Fast", "Stopped"])
async def test_boost_outside_eco_says_why(hass: HomeAssistant, mode: str) -> None:
    """A boost the Zappi ignores in Fast or Stopped mode is reported, not silent."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000021-charge_mode")

    with (
        patch(
            "pymyenergi.zappi.Zappi.charge_mode",
            new_callable=PropertyMock,
            return_value=mode,
        ),
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError, match="Eco or Eco\\+"),
    ):
        await hass.services.async_call(
            DOMAIN,
            "myenergi_boost",
            {ATTR_ENTITY_ID: entity_id, "amount": 5},
            blocking=True,
        )

    sent.assert_not_called()


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "unique_id"),
    [
        pytest.param(
            "myenergi_stop_boost",
            f"{ENTRY}-10000321-charge_mode",
            id="zappi-stop-boost-action",
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    action: str,
    unique_id: str,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        DOMAIN,
        action,
        get_entity_id(hass, SELECT_DOMAIN, unique_id),
        {},
        error,
        message,
    )


TWO_BAND_DAY = [
    {"from": "00:00", "to": "05:30", "price": 7},
    {"from": "05:30", "to": "24:00", "price": 36},
]
EVERY_DAY = [{"days": [1, 2, 3, 4, 5, 6, 0], "bands": TWO_BAND_DAY}]
STORED_SCHEDULE = {
    "days": [1, 2, 3, 4, 5, 6, 0],
    "energySetupId": "es-9",
    "tariffs": [
        {"fromMinutes": 0, "toMinutes": 330, "price": 7},
        {"fromMinutes": 330, "toMinutes": 1440, "price": 36},
    ],
}


@pytest.fixture
async def tariff_entry(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> ConfigEntry:
    """Return an entry with the app login, set up on the fake account API."""
    return await set_up_with_app_login(hass)


async def set_prices(hass: HomeAssistant, schedules) -> None:
    """Call the set_tariff_prices action."""
    await hass.services.async_call(
        DOMAIN, SERVICE_SET_TARIFF_PRICES, {"schedules": schedules}, blocking=True
    )


async def set_tariff(hass: HomeAssistant, supplier: str, tariff: str) -> None:
    """Call the set_energy_tariff action."""
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_ENERGY_TARIFF,
        {"supplier": supplier, "tariff": tariff},
        blocking=True,
    )


async def test_tariff_sensors_show_the_account_tariff(
    hass: HomeAssistant, tariff_entry: ConfigEntry
) -> None:
    """An entry with the app login shows the supplier and tariff of the account."""
    assert tariff_state(hass, "energy_supplier").state == "British Gas"
    assert tariff_state(hass, "energy_tariff").state == "Standard Variable"


async def test_actions_are_registered_without_an_entry(hass: HomeAssistant) -> None:
    """Automations can be checked even while no entry is loaded."""
    assert await async_setup_component(hass, DOMAIN, {})

    assert set(hass.services.async_services_for_domain(DOMAIN)) == {
        "myenergi_boost",
        "myenergi_smart_boost",
        "myenergi_stop_boost",
        "myenergi_unlock",
        "myenergi_eddi_boost",
        "myenergi_libbi_charge_target",
        SERVICE_SET_TARIFF_PRICES,
        SERVICE_SET_ENERGY_TARIFF,
    }


async def test_tariff_action_after_unload_says_why(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """The action stays after unload and explains that there is no tariff."""
    await hass.config_entries.async_unload(tariff_entry.entry_id)

    with pytest.raises(ServiceValidationError, match="No myenergi account tariff"):
        await set_prices(hass, EVERY_DAY)

    assert account_api.writes == []


async def test_tariff_actions_stay_while_another_entry_is_loaded(
    hass: HomeAssistant, tariff_entry: ConfigEntry
) -> None:
    """Unloading one of two entries leaves the actions for the other."""
    second = MockConfigEntry(
        entry_id="second", domain=DOMAIN, data=MOCK_APP_CONFIG, title=""
    )
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    await hass.config_entries.async_unload(tariff_entry.entry_id)

    assert hass.services.has_service(DOMAIN, SERVICE_SET_TARIFF_PRICES)


@pytest.mark.usefixtures("init_integration")
async def test_tariff_actions_need_the_app_login(hass: HomeAssistant) -> None:
    """An entry without the app login has no account tariff to change."""
    with pytest.raises(ServiceValidationError, match="No myenergi account tariff"):
        await set_prices(hass, EVERY_DAY)
    with pytest.raises(ServiceValidationError, match="No myenergi account tariff"):
        await set_tariff(hass, "Octopus", "Intelligent Octopus Go")


async def test_set_prices_saves_and_refreshes(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """The schedule is saved whole, and the tariff sensor shows it afterwards."""
    assert tariff_state(hass, "energy_tariff").attributes["schedule_count"] == 0

    await set_prices(hass, EVERY_DAY)

    [(method, path, body)] = account_api.writes
    assert (method, path) == ("POST", "/api/EnergySetup/SaveDualTariffEnergyPrices")
    assert body[0]["energySetupId"] == "es-1"
    assert body[0]["tariffs"][0] == {"fromMinutes": 0, "toMinutes": 330, "price": 7.0}
    assert tariff_state(hass, "energy_tariff").attributes["schedule_count"] == 1


async def test_set_prices_takes_the_setup_id_from_a_stored_schedule(
    hass: HomeAssistant,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """When a schedule is already stored, no location lookup is needed."""
    account_api.schedules = [STORED_SCHEDULE]
    await set_up_with_app_login(hass)
    account_api.locations = []

    await set_prices(hass, EVERY_DAY)

    assert account_api.writes[0][2][0]["energySetupId"] == "es-9"


async def test_set_prices_rejects_a_band_that_is_not_a_mapping(
    hass: HomeAssistant, tariff_entry: ConfigEntry
) -> None:
    """A band of the wrong type is a validation error, not a traceback."""
    with pytest.raises(ServiceValidationError, match="'from'"):
        await set_prices(hass, [{"days": [1], "bands": ["nope"]}])


async def test_set_prices_rejects_a_schedule_with_a_bad_value(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A schedule the app would refuse is a validation error, and nothing is saved."""
    with pytest.raises(ServiceValidationError, match="whole numbers"):
        await set_prices(hass, [{"days": ["Monday"], "bands": TWO_BAND_DAY}])

    assert account_api.writes == []


async def test_set_prices_warns_when_days_are_left_with_no_prices(
    hass: HomeAssistant,
    tariff_entry: ConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A partial save silently drops the other days, so it must be loud."""
    await set_prices(hass, [{"days": [1], "bands": TWO_BAND_DAY}])

    assert "no prices at all" in caplog.text


async def test_set_prices_raises_when_myenergi_refuses_the_save(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A save that myenergi answers with status 0 is an error."""
    account_api.save_reply = {"status": 0}

    with pytest.raises(HomeAssistantError, match="did not accept"):
        await set_prices(hass, EVERY_DAY)


async def test_set_prices_fails_when_the_location_has_no_energy_setup(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """Without an energy setup there is nothing to attach a schedule to."""
    account_api.locations = [{"address": {"id": 11}}]

    with pytest.raises(HomeAssistantError, match="no energy setup"):
        await set_prices(hass, EVERY_DAY)


async def test_location_falls_back_to_the_only_one(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """A hub whose location matches nothing still works if there is just one."""
    account_api.hub["locationId"] = 999
    await set_up_with_app_login(hass)

    await set_prices(hass, EVERY_DAY)

    assert account_api.writes[0][2][0]["energySetupId"] == "es-1"


async def test_location_is_ambiguous_with_several_and_no_match(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """With several locations and no match, the action says it cannot choose."""
    account_api.hub["locationId"] = 999
    account_api.locations = [
        LOCATION,
        {"address": {"id": 2}, "energySetup": {"id": "b"}},
    ]
    await set_up_with_app_login(hass)

    with pytest.raises(HomeAssistantError, match="which myenergi location"):
        await set_prices(hass, EVERY_DAY)


async def test_a_refused_write_is_a_clear_error_and_not_sent_again(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """pymyenergi renews the token and retries itself, so the action does not."""
    account_api.rejected_writes = 1

    with pytest.raises(HomeAssistantError, match="rejected the app credentials"):
        await set_prices(hass, EVERY_DAY)

    assert [method for method, _ in account_api.requests].count("POST") == 1
    assert account_api.writes == []


async def test_an_expired_app_login_signs_in_again_during_an_action(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A refused token renewal does not stop the action (#811)."""
    account_api.cognito.check_token.side_effect = [
        ClientError({"Error": {"Code": "NotAuthorizedException"}}, "Auth"),
        None,
        None,
        None,
    ]

    await set_prices(hass, EVERY_DAY)

    assert len(account_api.writes) == 1


async def test_a_token_refresh_rejected_twice_becomes_a_clear_error(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A token refresh that keeps failing shows what to check."""
    account_api.reject_token_refresh(99)

    with pytest.raises(HomeAssistantError, match="rejected the app credentials"):
        await set_prices(hass, EVERY_DAY)


async def test_app_login_unreachable_during_an_action_is_a_clear_error(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A login that cannot be reached is explained, and nothing is written."""
    account_api.cognito.check_token.side_effect = EndpointConnectionError(
        endpoint_url="cognito"
    )

    with pytest.raises(HomeAssistantError, match="Could not reach myenergi"):
        await set_prices(hass, EVERY_DAY)

    assert account_api.writes == []


async def test_set_energy_tariff_sends_the_matching_provider_row(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """The chosen tariff is saved on the location, and the sensors show it."""
    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    [(method, path, body)] = account_api.writes
    assert (method, path) == ("PUT", "/api/Location")
    assert body["address"] == LOCATION["address"]
    assert body["energySetup"]["energyTariff"] == "Intelligent Octopus Go"
    assert body["energySetup"]["id"] == "es-1"
    assert body["energySetup"]["energyProviderId"] == OCTOPUS_GO["guid"]
    assert tariff_state(hass, "energy_supplier").state == "Octopus"
    assert tariff_state(hass, "energy_tariff").state == "Intelligent Octopus Go"


async def test_set_energy_tariff_keeps_the_home_settings(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """Changing the tariff sends solar, heat pump and such back as they were."""
    stored = LOCATION["energySetup"]

    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    [(_, _, body)] = account_api.writes
    assert body["energySetup"] == {
        "id": "es-1",
        "energyProvider": "Octopus",
        "energyTariff": "Intelligent Octopus Go",
        "energyProviderId": OCTOPUS_GO["guid"],
        "isEconomy": True,
        **{key: stored[key] for key in HOME_SETTINGS},
    }
    assert body["energySetup"]["solarPanels"] is True
    assert body["energySetup"]["groundSourceHeatPump"] is True


@pytest.mark.parametrize("missing", HOME_SETTINGS)
async def test_set_energy_tariff_refuses_to_guess_a_home_setting(
    hass: HomeAssistant,
    tariff_entry: ConfigEntry,
    account_api: AccountApi,
    missing: str,
) -> None:
    """A setting missing from the reply stops the save instead of being reset."""
    energy_setup = dict(LOCATION["energySetup"])
    del energy_setup[missing]
    account_api.locations = [{**LOCATION, "energySetup": energy_setup}]

    with pytest.raises(HomeAssistantError, match=missing):
        await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    assert account_api.writes == []


async def test_set_energy_tariff_defaults_the_country_to_gb(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A hub without a country asks for the suppliers of Great Britain."""
    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    assert account_api.countries_asked == ["GB"]


async def test_set_energy_tariff_uses_the_hub_country(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """The suppliers asked for are those of the hub's country."""
    account_api.hub["locationCountryCode"] = "IE"
    await set_up_with_app_login(hass)

    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    assert account_api.countries_asked == ["IE"]


async def test_set_energy_tariff_lists_the_choices_when_the_tariff_is_unknown(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """An unknown tariff reports the valid ones, and nothing is saved."""
    with pytest.raises(ServiceValidationError, match="Intelligent Octopus Go"):
        await set_tariff(hass, "Octopus", "No Such Tariff")

    assert account_api.writes == []


async def test_set_energy_tariff_raises_when_myenergi_refuses(
    hass: HomeAssistant, tariff_entry: ConfigEntry, account_api: AccountApi
) -> None:
    """A save that myenergi answers with status 0 is an error."""
    account_api.save_reply = {"status": 0}

    with pytest.raises(HomeAssistantError, match="did not accept the new tariff"):
        await set_tariff(hass, "Octopus", "Intelligent Octopus Go")
