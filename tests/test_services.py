"""Test the myenergi actions (services).

Device actions (boost, stop boost, unlock) target a device's select entity.
Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new action, add a row.
"""

from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
import voluptuous as vol
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_AREA_ID
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.icon import async_get_icons
from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pymyenergi.exceptions import MyenergiException

from custom_components.myenergi.const import DOMAIN

from . import COMMAND_ERRORS
from . import MockConfigEntry
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id
from . import set_up_with_app_login
from .account_api import AccountApi
from .account_api import half_hour_prices
from .const import MOCK_APP_CONFIG
from .hub_api import HubApi

ENTRY = "77889900ab"
TODAY = date(2026, 12, 23)
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


ACTIONS = [
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_boost",
        {"amount": "44"},
        "pymyenergi.zappi.Zappi.start_boost",
        (44,),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "myenergi_smart_boost",
        {"amount": "11", "when": "12:13:14"},
        "pymyenergi.zappi.Zappi.start_smart_boost",
        (11, "1213"),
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
        ("Heater 1", 44),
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
@pytest.mark.parametrize("target_type", [ATTR_DEVICE_ID, ATTR_AREA_ID])
@pytest.mark.parametrize(
    ("site", "select", "action", "data", "target"),
    [
        pytest.param(
            "eddi2_harvi2_zappi2",
            f"{serials[0]}-{select}",
            action,
            data,
            target,
            id=action,
        )
        for serials, select, action, data, target, _ in ACTIONS
    ]
    + [
        pytest.param(
            "libbi1",
            "10000041-operating_mode",
            "myenergi_libbi_charge_target",
            {"chargetarget": 5000},
            "pymyenergi.libbi.Libbi.set_charge_target",
            id="myenergi_libbi_charge_target",
        )
    ],
)
async def test_action_on_a_device_or_area_sends_one_command(
    hass: HomeAssistant,
    area_registry: ar.AreaRegistry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    target_type: str,
    select: str,
    action: str,
    data: dict,
    target: str,
) -> None:
    """The command is sent once each time, though a Zappi has two selects."""
    entity_id = get_entity_id(hass, SELECT_DOMAIN, f"{ENTRY}-{select}")
    device_id = entity_registry.async_get(entity_id).device_id
    area_id = area_registry.async_create("Garage").id
    device_registry.async_update_device(device_id, area_id=area_id)
    targets = {ATTR_DEVICE_ID: device_id, ATTR_AREA_ID: area_id}

    with patch(target, autospec=True) as sent:
        for times in (1, 2):
            await hass.services.async_call(
                DOMAIN,
                action,
                {target_type: targets[target_type], **data},
                blocking=True,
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
        pytest.raises(ServiceValidationError, match="does not support this action"),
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


@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.usefixtures("init_integration")
async def test_libbi_charge_target_without_app_login(hass: HomeAssistant) -> None:
    """The library then sends nothing, so the user is told instead."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000041-operating_mode")

    with pytest.raises(ServiceValidationError, match="myenergi app login"):
        await hass.services.async_call(
            DOMAIN,
            "myenergi_libbi_charge_target",
            {ATTR_ENTITY_ID: entity_id, "chargetarget": 5000},
            blocking=True,
        )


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
        "get_prices",
    }


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "action", "data", "target", "arguments"),
    [
        (
            "10000021-charge_mode",
            "myenergi_boost",
            {"amount": "7.5"},
            "pymyenergi.zappi.Zappi.start_boost",
            (7,),
        ),
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 7.5, "when": "7:00"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (7, "0700"),
        ),
        # Without a colon, as some automations write it
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 7, "when": "0700"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (7, "0700"),
        ),
        (
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": "20.0"},
            "pymyenergi.eddi.Eddi.manual_boost",
            ("Heater 1", 20),
        ),
    ],
)
async def test_action_values_have_the_types_the_library_declares(
    hass: HomeAssistant,
    unique_id: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """Text and fractions from an automation are converted as they come in."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{unique_id}")

    with patch(target, autospec=True) as sent:
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    received = sent.call_args.args[1:]
    assert received == arguments
    assert [type(value) for value in received] == [type(value) for value in arguments]


@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.usefixtures("init_integration")
async def test_the_libbi_charge_target_is_a_whole_number(hass: HomeAssistant) -> None:
    """Wh are whole, also when an automation calculates a fraction."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000041-operating_mode")

    with patch("pymyenergi.libbi.Libbi.set_charge_target", autospec=True) as sent:
        await hass.services.async_call(
            DOMAIN,
            "myenergi_libbi_charge_target",
            {ATTR_ENTITY_ID: entity_id, "chargetarget": "1000.5"},
            blocking=True,
        )

    value = sent.call_args.args[1]
    assert (value, type(value)) == (1000, int)


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "action", "data"),
    [
        (
            "10000021-charge_mode",
            "myenergi_smart_boost",
            {"amount": 5, "when": "soon"},
        ),
        (
            "10000001-operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": -5},
        ),
    ],
)
async def test_action_refuses_a_value_that_cannot_be_sent(
    hass: HomeAssistant, unique_id: str, action: str, data: dict
) -> None:
    """Home Assistant rejects the action instead of sending something broken."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{unique_id}")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(vol.Invalid),
    ):
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    sent.assert_not_called()


LIMITS = [
    (
        "eddi2_harvi2_zappi2",
        "10000021-charge_mode",
        "myenergi_boost",
        "amount",
        "pymyenergi.zappi.Zappi.start_boost",
        (1, 100),
        [0, 101],
    ),
    (
        "eddi2_harvi2_zappi2",
        "10000021-charge_mode",
        "myenergi_smart_boost",
        "amount",
        "pymyenergi.zappi.Zappi.start_smart_boost",
        (1, 100),
        [0, 101],
    ),
    # Longer than the editor offers has always worked in YAML
    (
        "eddi2_harvi2_zappi2",
        "10000001-operating_mode",
        "myenergi_eddi_boost",
        "time",
        "pymyenergi.eddi.Eddi.manual_boost",
        (0, 240),
        [-1],
    ),
    (
        "libbi1",
        "10000041-operating_mode",
        "myenergi_libbi_charge_target",
        "chargetarget",
        "pymyenergi.libbi.Libbi.set_charge_target",
        (0, 20400),
        [-1, 20401],
    ),
]
OTHER_FIELDS = {
    "myenergi_smart_boost": {"when": "07:00"},
    "myenergi_eddi_boost": {"target": "Heater 1"},
}


@pytest.mark.parametrize(
    ("site", "select", "action", "field", "target", "limits", "refused"), LIMITS
)
@pytest.mark.usefixtures("init_integration")
async def test_action_editor_offers_what_the_action_takes(
    hass: HomeAssistant,
    select: str,
    action: str,
    field: str,
    target: str,
    limits: tuple[int, int],
    refused: list[int],
) -> None:
    """The lowest and highest value in the editor work, and past them is refused."""
    entity_id = get_entity_id(hass, SELECT_DOMAIN, f"{ENTRY}-{select}")

    async def call(value: int) -> None:
        data = {field: value, **OTHER_FIELDS.get(action, {})}
        await hass.services.async_call(
            DOMAIN, action, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )

    fields = (await async_get_all_descriptions(hass))[DOMAIN][action]["fields"]
    editor = fields[field]["selector"]["number"]
    assert (editor["min"], editor["max"]) == limits
    with patch(target, autospec=True) as sent:
        for value in limits:
            await call(value)
        assert sent.call_count == 2
        for value in refused:
            with pytest.raises(vol.Invalid):
                await call(value)


async def test_every_action_has_texts_and_an_icon(hass: HomeAssistant) -> None:
    """Without a name in en.json, the editor shows the technical name."""
    assert await async_setup_component(hass, DOMAIN, {})
    descriptions = (await async_get_all_descriptions(hass))[DOMAIN]
    texts = await async_get_translations(hass, "en", "services", [DOMAIN])
    icons = (await async_get_icons(hass, "services", [DOMAIN]))[DOMAIN]

    expected = {
        f"component.{DOMAIN}.services.{path}.{text}"
        for action, description in descriptions.items()
        for path in (
            action,
            *(f"{action}.fields.{field}" for field in description["fields"]),
        )
        for text in ("name", "description")
    }
    assert set(texts) == expected
    assert set(icons) == set(descriptions)


@pytest.mark.usefixtures("init_integration")
async def test_action_on_an_area_reaches_every_device(
    hass: HomeAssistant,
    area_registry: ar.AreaRegistry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Two Zappis in one area each get the command once."""
    area_id = area_registry.async_create("Garage").id
    for serial in ZAPPIS:
        entity_id = get_entity_id(hass, SELECT_DOMAIN, f"{ENTRY}-{serial}-charge_mode")
        device_id = entity_registry.async_get(entity_id).device_id
        device_registry.async_update_device(device_id, area_id=area_id)

    with patch("pymyenergi.zappi.Zappi.unlock", autospec=True) as sent:
        await hass.services.async_call(
            DOMAIN, "myenergi_unlock", {ATTR_AREA_ID: area_id}, blocking=True
        )

    assert sorted(call.args[0].serial_number for call in sent.call_args_list) == ZAPPIS


async def _get_prices(hass: HomeAssistant, **data) -> list[dict]:
    """Call get_prices and return the list it gives."""
    reply = await hass.services.async_call(
        DOMAIN, "get_prices", data, blocking=True, return_response=True
    )
    return reply["prices"]


@pytest.fixture
def noon(freezer: FrozenDateTimeFactory) -> None:
    """Make it noon of 23 Dec 2026."""
    freezer.move_to(datetime.combine(TODAY, time(12), dt_util.DEFAULT_TIME_ZONE))


@pytest.mark.parametrize(
    ("data", "first"),
    [
        pytest.param({}, 0.14001, id="today"),
        pytest.param({"date": "2026-12-24"}, 0.02793, id="tomorrow"),
        pytest.param({"date": "2026-12-20"}, 0.05, id="earlier-day"),
    ],
)
async def test_get_prices(
    hass: HomeAssistant,
    noon: None,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    data: dict,
    first: float,
) -> None:
    """The half-hour prices of a day, per kWh, also of a day not read before."""
    days = {TODAY: 14.001, TODAY + timedelta(days=1): 2.793, date(2026, 12, 20): 5.0}
    account_api.prices = {
        day.isoformat(): half_hour_prices(day, price) for day, price in days.items()
    }
    await set_up_with_app_login(hass)

    prices = await _get_prices(hass, **data)

    day = data.get("date", TODAY.isoformat())
    assert len(prices) == 48
    assert prices[0] == {
        "start": f"{day}T00:00:00-08:00",
        "end": f"{day}T00:30:00-08:00",
        "price": first,
    }


async def test_get_prices_of_a_fixed_tariff(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A saved schedule gives the same list, for any day."""
    account_api.schedules = [
        {
            "days": [0, 1, 2, 3, 4, 5, 6],
            "tariffs": [{"fromMinutes": 0, "toMinutes": 1440, "price": 36}],
        }
    ]
    await set_up_with_app_login(hass)

    prices = await _get_prices(hass, date="2027-01-15")

    assert [price["price"] for price in prices] == [0.36] * 48


async def test_get_prices_not_published_yet(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A day without prices gives an empty list."""
    await set_up_with_app_login(hass)

    assert await _get_prices(hass, date="2026-12-24") == []


async def test_get_prices_when_myenergi_cannot_be_read(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A failing read is an error, not an empty list."""
    await set_up_with_app_login(hass)
    account_api.price_error = MyenergiException(500)

    with pytest.raises(HomeAssistantError) as error:
        await _get_prices(hass)

    assert error.value.translation_key == "prices_not_read"


@pytest.mark.usefixtures("init_integration")
async def test_get_prices_needs_the_app_login(hass: HomeAssistant) -> None:
    """Without the app login there is no tariff to read."""
    with pytest.raises(ServiceValidationError) as error:
        await _get_prices(hass)

    assert error.value.translation_key == "no_tariff_account"


async def test_get_prices_of_one_of_two_accounts(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """With two accounts the call has to say which one, and gets its prices."""
    account_api.prices = {TODAY.isoformat(): half_hour_prices(TODAY, 14.001)}
    first = await set_up_with_app_login(hass)
    second = MockConfigEntry(
        entry_id="second", domain=DOMAIN, data=MOCK_APP_CONFIG, title=""
    )
    second.add_to_hass(hass)
    account_api.prices = {TODAY.isoformat(): half_hour_prices(TODAY, 30.001)}
    await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as error:
        await _get_prices(hass)
    assert error.value.translation_key == "which_tariff_account"

    for entry, price in ((first, 0.14001), (second, 0.30001)):
        prices = await _get_prices(hass, config_entry_id=entry.entry_id)
        assert len(prices) == 48
        assert prices[0]["price"] == price


async def test_get_prices_before_the_tariff_was_read(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """When the tariff could not be read at all, the action says so."""
    account_api.read_error = MyenergiException(500)
    await set_up_with_app_login(hass)

    with pytest.raises(HomeAssistantError) as error:
        await _get_prices(hass)

    assert error.value.translation_key == "prices_not_read"


async def test_get_prices_of_a_day_the_schedule_skips(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A schedule without the asked weekday gives an empty list, without a read."""
    account_api.schedules = [
        {
            "days": [0],
            "tariffs": [{"fromMinutes": 0, "toMinutes": 1440, "price": 36}],
        }
    ]
    await set_up_with_app_login(hass)

    assert await _get_prices(hass, date="2026-12-23") == []
    paths = [path for _, path in account_api.requests]
    assert not [path for path in paths if path.endswith("GetBestPriceIntervalsGraph")]


async def test_get_prices_does_not_guess_when_an_account_is_not_loaded(
    hass: HomeAssistant, noon: None, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """The other account's prices are not given for one that failed to load."""
    await set_up_with_app_login(hass)
    MockConfigEntry(
        entry_id="second", domain=DOMAIN, data=MOCK_APP_CONFIG, title=""
    ).add_to_hass(hass)

    with pytest.raises(ServiceValidationError) as error:
        await _get_prices(hass)

    assert error.value.translation_key == "which_tariff_account"
