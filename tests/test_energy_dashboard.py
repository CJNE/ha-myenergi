"""Test the sensors in the Home Assistant Energy dashboard.

Grid, device and battery sensors are checked with the validation Home
Assistant runs on the Energy settings.

The dashboard's cost sensor multiplies the energy used by the price sensor's
state. It reads only the energy part of the price unit and ignores the
currency, so the price must be in the main unit, not in pence.
"""

from datetime import timedelta
from inspect import signature
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.energy import async_get_manager
from homeassistant.components.energy.data import BatterySourceType
from homeassistant.components.energy.data import DeviceConsumption
from homeassistant.components.energy.data import GridSourceType
from homeassistant.components.energy.validate import async_validate
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_last_short_term_statistics
from homeassistant.components.recorder.tasks import StatisticsTask
from homeassistant.components.recorder.util import session_scope
from homeassistant.components.sensor.recorder import update_statistics_issues
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import CONF_SOLAR_ENERGY_SENSOR
from custom_components.myenergi.const import DOMAIN

from . import create_mock_myenergi_config_entry
from . import get_entity_id
from . import next_poll
from .account_api import AccountApi
from .const import MOCK_APP_CONFIG
from .hub_api import JOULES
from .hub_api import HubApi
from .test_sensor import ALL_DAYS_AT_36_PENCE

ENERGY = "sensor.grid_import_total"


@pytest.fixture(name="auto_enable_custom_integrations", autouse=True)
def auto_enable_custom_integrations(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """Start the recorder before `hass`, which it requires (replaces conftest)."""


def _grid_source(price_id: str) -> dict:
    """A grid connection in the Energy preferences of this Home Assistant."""
    flow = {
        "stat_energy_from": ENERGY,
        "stat_cost": None,
        "entity_energy_price": price_id,
        "number_energy_price": None,
    }
    # Older releases list the import and export meters of the grid separately.
    if "flow_from" in GridSourceType.__annotations__:
        return {
            "type": "grid",
            "flow_from": [flow],
            "flow_to": [],
            "cost_adjustment_day": 0,
        }
    return {
        "type": "grid",
        **flow,
        "stat_energy_to": None,
        "stat_compensation": None,
        "entity_energy_price_export": None,
        "number_energy_price_export": None,
    }


async def test_energy_dashboard_cost(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """10 kWh at 36p costs 3.60 pounds."""
    hass.config.currency = "GBP"
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    price_id = get_entity_id(
        hass, "sensor", f"{entry.entry_id}-{MOCK_APP_CONFIG['username']}-import_price"
    )

    attributes = {"unit_of_measurement": "kWh", "state_class": "total_increasing"}
    hass.states.async_set(ENERGY, "100", attributes)
    assert await async_setup_component(hass, "energy", {})
    await (await async_get_manager(hass)).async_update(
        {"energy_sources": [_grid_source(price_id)]}
    )
    await hass.async_block_till_done()
    hass.states.async_set(ENERGY, "110", attributes)
    await hass.async_block_till_done()

    cost_state = hass.states.get(hass.data["energy"]["cost_sensors"][ENERGY])
    assert float(cost_state.state) == pytest.approx(3.6)


async def _compile_statistics(hass: HomeAssistant, freezer) -> None:
    """Compile the statistics of the current 5 minutes, then move on 5 minutes."""
    now = dt_util.utcnow()
    start = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    get_instance(hass).queue_task(StatisticsTask(start, False))
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    freezer.tick(timedelta(minutes=5))
    await hass.async_block_till_done()


async def test_old_pence_statistics_get_a_units_changed_repair(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Statistics stored in p/kWh by an earlier version are flagged, not converted."""
    hass.config.currency = "GBP"
    freezer.move_to("2026-12-23 10:00:30+00:00")
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    # What an install of an earlier version has: the entity and its statistics.
    price_id = (
        er.async_get(hass)
        .async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry.entry_id}-{MOCK_APP_CONFIG['username']}-import_price",
            config_entry=entry,
        )
        .entity_id
    )
    assert await async_setup_component(hass, "sensor", {})
    hass.states.async_set(
        price_id, "36", {"unit_of_measurement": "p/kWh", "state_class": "measurement"}
    )
    await _compile_statistics(hass, freezer)
    hass.states.async_remove(price_id)
    await _compile_statistics(hass, freezer)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)
    # What the Repairs page asks the recorder to do.
    parameters = signature(update_statistics_issues).parameters

    def check() -> None:
        with session_scope(hass=hass, read_only=True) as session:
            # Newer releases also take the units set on each entity.
            extra = [{}] if "custom_units_for_entities" in parameters else []
            update_statistics_issues(hass, session, *extra)

    await get_instance(hass).async_add_executor_job(check)
    await hass.async_block_till_done()

    assert hass.states.get(price_id).attributes["unit_of_measurement"] == "GBP/kWh"
    issue = ir.async_get(hass).async_get_issue("sensor", f"units_changed_{price_id}")
    assert issue is not None
    assert issue.translation_placeholders["metadata_unit"] == "p/kWh"
    assert issue.translation_placeholders["state_unit"] == "GBP/kWh"


async def _validation_issues(
    hass: HomeAssistant,
    sources: list,
    devices: list[str],
    device_power: dict[str, str] | None = None,
) -> list:
    """Save these Energy preferences and return what Home Assistant finds wrong."""
    assert await async_setup_component(hass, "energy", {})
    await (await async_get_manager(hass)).async_update(
        {
            "energy_sources": sources,
            "device_consumption": [
                {"stat_consumption": entity_id, "name": None}
                | (
                    {"stat_rate": device_power[entity_id]}
                    if device_power and entity_id in device_power
                    else {}
                )
                for entity_id in devices
            ],
        }
    )
    await hass.async_block_till_done()
    result = (await async_validate(hass)).as_dict()
    return [
        issue
        for group in ("energy_sources", "device_consumption")
        for found in result[group]
        for issue in found
    ]


def _sensor(hass: HomeAssistant, unique_id: str) -> str:
    return get_entity_id(hass, "sensor", unique_id)


def _grid_meters(grid_import: str, grid_export: str, power: str) -> dict:
    """A grid connection with both meters, in either preference format."""
    # Older releases list the meters separately and have no power sensor here.
    if "flow_from" in GridSourceType.__annotations__:
        price = {"entity_energy_price": None, "number_energy_price": None}
        return {
            "type": "grid",
            "flow_from": [
                {"stat_energy_from": grid_import, "stat_cost": None, **price}
            ],
            "flow_to": [
                {"stat_energy_to": grid_export, "stat_compensation": None, **price}
            ],
            "cost_adjustment_day": 0,
        }
    return {
        "type": "grid",
        "stat_energy_from": grid_import,
        "stat_energy_to": grid_export,
        "stat_rate": power,
        "stat_cost": None,
        "entity_energy_price": None,
        "number_energy_price": None,
        "stat_compensation": None,
        "entity_energy_price_export": None,
        "number_energy_price_export": None,
    }


async def test_grid_and_device_sensors_are_accepted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The grid sensors and each Zappi and Eddi energy sensor pass validation.

    Home Assistant checks their device class, unit, state class, that the value
    is not negative and that they have statistics.
    """
    freezer.move_to("2026-12-23 10:00:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)

    grid = _grid_meters(
        _sensor(hass, "77889900ab-hub-test_username-energy_imported"),
        _sensor(hass, "77889900ab-hub-test_username-energy_exported"),
        _sensor(hass, "77889900ab-hub-test_username-power_grid"),
    )
    devices = [
        _sensor(hass, f"77889900ab-{serial}-energy_total")
        for serial in (10000001, 10000002, 10000021, 10000321)
    ]

    assert await _validation_issues(hass, [grid], devices) == []


async def test_solar_and_two_power_sensors_are_accepted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The solar, "Two sensors" grid and device power setup docs/energy.md lists.

    Releases without these power settings only check the energy sensors.
    """
    freezer.move_to("2026-12-23 10:00:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)

    hub = "77889900ab-hub-test_username"
    sources = [
        {
            "type": "solar",
            "stat_energy_from": _sensor(hass, f"{hub}-energy_generated"),
            "config_entry_solar_forecast": None,
        }
    ]
    used = _sensor(hass, "77889900ab-10000021-energy_total")
    device_power = {}
    if "stat_rate" in DeviceConsumption.__annotations__:
        sources[0]["stat_rate"] = _sensor(hass, f"{hub}-power_generation")
        device_power[used] = _sensor(hass, "77889900ab-10000021-power-ct_internal_load")
    if "power_config" in GridSourceType.__annotations__:
        grid = _grid_meters(
            _sensor(hass, f"{hub}-energy_imported"),
            _sensor(hass, f"{hub}-energy_exported"),
            _sensor(hass, f"{hub}-power_grid"),
        )
        del grid["stat_rate"]
        grid["power_config"] = {
            "stat_rate_from": _sensor(hass, f"{hub}-power_import"),
            "stat_rate_to": _sensor(hass, f"{hub}-power_export"),
        }
        sources.append(grid)

    # Home Assistant makes its own net power sensor from the two, and that one
    # needs statistics too before it passes.
    await _validation_issues(hass, sources, [used], device_power)
    await _compile_statistics(hass, freezer)

    assert await _validation_issues(hass, sources, [used], device_power) == []


async def test_validation_reports_a_sensor_that_is_not_energy(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The check above can fail: a status sensor is not accepted as a device."""
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    status = _sensor(hass, "77889900ab-10000021-overall_status")

    assert await _validation_issues(hass, [], [status]) != []


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_battery_sensors_are_accepted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The Libbi charge and discharge sensors pass as a home battery.

    Not confirmed with a real Libbi: the history values are made up, so this
    only shows that Home Assistant accepts the sensors.
    """
    freezer.move_to("2026-12-23 10:00:30+00:00")
    mock_myenergi.history["L"] = [{"bcp1": 3 * JOULES, "bdp1": 2 * JOULES}]
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)

    charge = _sensor(hass, "77889900ab-10000041-battery_charge")
    discharge = _sensor(hass, "77889900ab-10000041-battery_discharge")
    assert hass.states.get(charge).state == "3.0"
    assert hass.states.get(discharge).state == "2.0"
    battery = {
        "type": "battery",
        "stat_energy_from": discharge,
        "stat_energy_to": charge,
    }
    # Releases before 2026.6 have no field for the state of charge.
    if "stat_soc" in BatterySourceType.__annotations__:
        battery["stat_soc"] = _sensor(hass, "77889900ab-10000041-state_of_charge")

    assert await _validation_issues(hass, [battery], []) == []


async def test_house_is_accepted_as_a_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The corrected House sensors pass as an individual device, as the README says."""
    freezer.move_to("2026-12-23 20:00:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)

    energy = _sensor(hass, "77889900ab-hub-test_username-energy_house")
    device_power = {}
    if "stat_rate" in DeviceConsumption.__annotations__:
        device_power[energy] = _sensor(hass, "77889900ab-hub-test_username-house_power")

    assert await _validation_issues(hass, [], [energy], device_power) == []


async def test_today_counter_survives_the_midnight_reset(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """A "today" sensor that starts again at zero only adds what was used.

    The sensor goes 2, 10, 12, then starts a new day at 1, then 3. The statistics
    the dashboard shows add up 8 + 2 + 1 + 2 kWh: nothing negative or counted
    twice.
    """
    freezer.move_to("2026-12-23 23:50:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    used = _sensor(hass, "77889900ab-10000021-energy_total")

    for kwh in (10, 12, 1, 3):
        mock_myenergi.history["Z"] = [{"h1d": kwh * JOULES}]
        # A new history value is read five minutes after the last one
        await next_poll(hass, freezer, timedelta(minutes=5))
        assert float(hass.states.get(used).state) == kwh
        await _compile_statistics(hass, freezer)

    last = await get_instance(hass).async_add_executor_job(
        get_last_short_term_statistics, hass, 1, used, True, {"sum"}
    )
    assert last[used][0]["sum"] == pytest.approx(13)


@pytest.mark.parametrize(
    "unique_id",
    [
        pytest.param("77889900ab-10000021-ct_grid", id="zappi"),
        pytest.param("77889900ab-hub-test_username-energy_grid", id="hub"),
    ],
)
async def test_net_counter_can_go_down(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    unique_id: str,
) -> None:
    """Exporting lowers the grid net energy; that is not a meter that was reset.

    The sensor goes 2, 5, 3, then starts a new day at -1, then 1. The statistics
    add up 3 - 2 - 1 + 2 kWh.
    """
    # Tests run in the US/Pacific time zone: a new day starts at 08:00 UTC
    freezer.move_to("2026-12-24 07:30:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    # New installs do not get the Zappi's sensor; older ones keep it
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, unique_id, config_entry=entry
    )
    # The hub takes its totals from the Eddi
    for device in ("Z", "E"):
        mock_myenergi.history[device] = [{"imp": 2 * JOULES}]
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    net = _sensor(hass, unique_id)

    for kwh in (2, 5, 3, -1, 1):
        for device in ("Z", "E"):
            mock_myenergi.history[device] = [{"imp": kwh * JOULES}]
        await next_poll(hass, freezer, timedelta(minutes=5))
        assert float(hass.states.get(net).state) == kwh
        await _compile_statistics(hass, freezer)

    last = await get_instance(hass).async_add_executor_job(
        get_last_short_term_statistics, hass, 1, net, True, {"sum"}
    )
    assert last[net][0]["sum"] == pytest.approx(2)


async def test_net_counter_keeps_its_day_when_history_cannot_be_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """Yesterday's total is not presented as today's after a failed read."""
    # Tests run in the US/Pacific time zone: a new day starts at 08:00 UTC
    freezer.move_to("2026-12-24 07:30:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, "77889900ab-10000021-ct_grid", config_entry=entry
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    net = _sensor(hass, "77889900ab-10000021-ct_grid")
    before = hass.states.get(net)

    mock_myenergi.history["Z"] = TimeoutException()
    await next_poll(hass, freezer, timedelta(minutes=40))

    after = hass.states.get(net)
    assert after.state == before.state
    assert after.attributes["last_reset"] == "2026-12-23T08:00:00+00:00"


async def test_hub_net_energy_is_unknown_when_a_new_day_cannot_be_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """The hub shows no grid energy until the new day is read, not yesterday's."""
    # Tests run in the US/Pacific time zone: a new day starts at 08:00 UTC
    freezer.move_to("2026-12-24 07:30:30+00:00")
    # The hub takes its totals from the Eddi
    mock_myenergi.history["E"] = [{"imp": 2 * JOULES, "exp": 5 * JOULES}]
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    net = _sensor(hass, "77889900ab-hub-test_username-energy_grid")
    assert hass.states.get(net).state == "-3.0"
    assert hass.states.get(net).attributes["last_reset"] == "2026-12-23T08:00:00+00:00"

    mock_myenergi.history["E"] = TimeoutException()
    await next_poll(hass, freezer, timedelta(minutes=40))

    assert hass.states.get(net).state == STATE_UNKNOWN


async def test_a_failing_device_does_not_keep_yesterday_for_the_others(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
) -> None:
    """A net counter that was read starts its new day, though another failed."""
    # Tests run in the US/Pacific time zone: a new day starts at 08:00 UTC
    freezer.move_to("2026-12-24 07:30:30+00:00")
    entry = create_mock_myenergi_config_entry(hass)
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, "77889900ab-10000021-ct_grid", config_entry=entry
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    net = _sensor(hass, "77889900ab-10000021-ct_grid")

    mock_myenergi.history["E"] = MyenergiException("no history")
    await next_poll(hass, freezer, timedelta(minutes=40))

    last_reset = hass.states.get(net).attributes["last_reset"]
    assert last_reset == "2026-12-24T08:00:00+00:00"


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_uses_the_solar_energy_sensor(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
) -> None:
    """Today's change of the chosen sensor replaces myenergi's solar energy.

    The sensor goes from 100 to 102.5 kWh: 10 - 2 + 2.5 - 4 = 6.5 kWh.
    """
    freezer.move_to("2026-12-23 20:00:30+00:00")
    assert await async_setup_component(hass, "sensor", {})
    attributes = {
        "device_class": "energy",
        "unit_of_measurement": "kWh",
        "state_class": "total_increasing",
    }
    for total in ("100", "102.5"):
        hass.states.async_set("sensor.roof_energy", total, attributes)
        await _compile_statistics(hass, freezer)

    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_ENERGY_SENSOR: "sensor.roof_energy"}
    )
    history = {
        "grid_import": 10.0,
        "grid_export": 2.0,
        "generated": 0.0,
        "device_total": 4.0,
    }
    with patch("pymyenergi.zappi.Zappi.fetch_history_data", return_value=history):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    house = _sensor(hass, "77889900ab-hub-test_username-energy_house")
    assert hass.states.get(house).state == "6.5"


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_is_unknown_when_the_solar_energy_sensor_is_gone(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """A removed or renamed sensor is not counted as no solar."""
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_ENERGY_SENSOR: "sensor.removed"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    house = _sensor(hass, "77889900ab-hub-test_username-energy_house")
    assert hass.states.get(house).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_does_not_use_yesterdays_solar_energy(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
) -> None:
    """When the read fails halfway on a new day, the solar energy is still old."""
    # Tests run in the US/Pacific time zone: a new day starts at 08:00 UTC
    freezer.move_to("2026-12-24 07:30:30+00:00")
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_ENERGY_SENSOR: "sensor.roof_energy"}
    )
    history = {
        "grid_import": 10.0,
        "grid_export": 2.0,
        "generated": 0.0,
        "device_total": 4.0,
    }
    read_history = MyenergiClient.refresh_history

    async def read_and_fail(client: MyenergiClient, *args: object) -> None:
        await read_history(client, *args)
        raise TimeoutException

    with (
        patch("pymyenergi.zappi.Zappi.fetch_history_data", return_value=history),
        patch(
            "custom_components.myenergi.house.statistic_during_period",
            return_value={"change": 2.5},
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        house = _sensor(hass, "77889900ab-hub-test_username-energy_house")
        assert hass.states.get(house).state == "6.5"

        with patch.object(MyenergiClient, "refresh_history", read_and_fail):
            await next_poll(hass, freezer, timedelta(minutes=40))

    assert hass.states.get(house).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_is_unknown_when_statistics_cannot_be_read(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A recorder that fails takes only House energy with it, and warns once."""
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_ENERGY_SENSOR: "sensor.roof_energy"}
    )
    with patch(
        "custom_components.myenergi.house.statistic_during_period",
        side_effect=RuntimeError("database is locked"),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await next_poll(hass, freezer, timedelta(minutes=5))

    house = _sensor(hass, "77889900ab-hub-test_username-energy_house")
    assert hass.states.get(house).state == STATE_UNKNOWN
    grid = _sensor(hass, "77889900ab-hub-test_username-energy_imported")
    assert hass.states.get(grid).state != STATE_UNKNOWN
    assert caplog.text.count("Could not read the statistics") == 1
