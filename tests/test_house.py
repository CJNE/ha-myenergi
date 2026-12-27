"""Test the power and energy of the home and the house.

"Home" follows the myenergi app. "House" corrects it for hybrid inverter and
storage clamps, and for a solar sensor of another integration. House energy with
a solar energy sensor needs the recorder: see `test_energy_dashboard.py`.
"""

from collections.abc import Iterator
from datetime import timedelta
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi.const import CONF_SOLAR_ENERGY_SENSOR
from custom_components.myenergi.const import CONF_SOLAR_POWER_SENSOR
from custom_components.myenergi.const import DOMAIN

from . import create_mock_myenergi_config_entry
from . import get_entity_id
from . import logged_problems
from . import mock_restore_cache_with_extra_data
from . import next_poll
from .hub_api import HubApi

HUB = "77889900ab-hub-test_username"


@pytest.fixture(name="home_power")
def home_power_fixture() -> Iterator[PropertyMock]:
    """Set the hub's home power with `home_power.return_value`, in W."""
    with patch(
        "pymyenergi.client.MyenergiClient.consumption_home",
        new_callable=PropertyMock,
        return_value=600,
    ) as home_power:
        yield home_power


def _home_energy(hass: HomeAssistant) -> State:
    return hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-energy_home"))


async def _start_home_energy(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, start: str
) -> ConfigEntry:
    """Set the integration up at this time."""
    freezer.move_to(start)
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_adds_up_home_power(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """Energy is the average of two readings times the time between them.

    From 600 W to 1200 W in 5 minutes is 900 W x 1/12 hour = 0.075 kWh.
    """
    await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")
    assert float(_home_energy(hass).state) == 0

    home_power.return_value = 1200
    await next_poll(hass, freezer, timedelta(minutes=5))

    assert float(_home_energy(hass).state) == pytest.approx(0.075, abs=0.001)


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_starts_again_at_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """A new local day counts from midnight, not from the last reading before it.

    Tests run in the US/Pacific time zone: the day starts at 08:00 UTC. The poll
    is 3 minutes after midnight, so 600 W gives 0.03 kWh.
    """
    await _start_home_energy(hass, freezer, "2026-12-24 07:52:58+00:00")
    await next_poll(hass, freezer, timedelta(minutes=5))
    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)
    assert _home_energy(hass).attributes["last_reset"] == "2026-12-23T08:00:00+00:00"

    await next_poll(hass, freezer, timedelta(minutes=5))

    assert float(_home_energy(hass).state) == pytest.approx(0.03, abs=0.001)
    assert _home_energy(hass).attributes["last_reset"] == "2026-12-24T08:00:00+00:00"


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_keeps_its_total_after_a_reload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """The total of today is still there after a reload; yesterday's is not."""
    entry = await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")
    await next_poll(hass, freezer, timedelta(minutes=5))
    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)

    await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(days=1))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(_home_energy(hass).state) == 0


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_restarts_when_a_poll_runs_past_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """The total and its start change together, or statistics count a drop.

    The cloud totals are then still those of yesterday.
    """
    await _start_home_energy(hass, freezer, "2026-12-25 07:58:00+00:00")
    refresh = MyenergiClient.refresh

    async def slow_refresh(client: MyenergiClient) -> None:
        await refresh(client)
        freezer.move_to("2026-12-25 08:00:02+00:00")

    with patch.object(MyenergiClient, "refresh", slow_refresh):
        await next_poll(hass, freezer, timedelta(seconds=118))

    energy = _home_energy(hass)
    assert float(energy.state) == pytest.approx(0, abs=0.001)
    assert energy.attributes["last_reset"] == "2026-12-25T08:00:00+00:00"


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.parametrize("key", ["energy_home", "energy_house"])
async def test_energy_continues_from_what_an_older_version_saved(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
    key: str,
) -> None:
    """An update in the middle of the day does not lose the total of version 0.4.0."""
    state = State(f"sensor.saved_{key}", "1.234")
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{HUB}-{key}", suggested_object_id=f"saved_{key}"
    )
    saved = {"energy": 1.2341, "last_reset": "2026-12-24T08:00:00+00:00"}
    mock_restore_cache_with_extra_data(hass, [(state, saved)])

    await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")

    assert hass.states.get(state.entity_id).state == "1.234"


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_keeps_its_total_after_a_reload_in_an_outage(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """The total also comes back when the sensor was unavailable at the reload."""
    entry = await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")
    await next_poll(hass, freezer, timedelta(minutes=5))
    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException):
        await next_poll(hass, freezer)
    assert _home_energy(hass).state == STATE_UNAVAILABLE

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_does_not_guess_a_long_gap(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """Time without a reading adds nothing when it lasts longer than 10 minutes."""
    await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")

    await next_poll(hass, freezer, timedelta(minutes=30))
    assert float(_home_energy(hass).state) == 0

    await next_poll(hass, freezer, timedelta(minutes=5))
    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_bridges_a_missing_reading(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """One reading without home power is bridged by the ones around it."""
    await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")

    home_power.return_value = None
    await next_poll(hass, freezer, timedelta(minutes=2))
    home_power.return_value = 600
    await next_poll(hass, freezer, timedelta(minutes=3))

    assert float(_home_energy(hass).state) == pytest.approx(0.05, abs=0.001)


# With a Libbi, the energy is added up from power
@pytest.mark.parametrize("site", ["libbi1"])
async def test_home_energy_is_unknown_without_home_power(
    hass: HomeAssistant, mock_myenergi: HubApi, home_power: PropertyMock
) -> None:
    """A site that never sends grid power gets no made-up 0 kWh."""
    home_power.return_value = None
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _home_energy(hass).state == STATE_UNKNOWN


def _house_power(hass: HomeAssistant) -> str:
    return hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-house_power")).state


def _set_solar(hass: HomeAssistant, state: str, unit: str = "W") -> None:
    """Set the solar sensor of another integration."""
    hass.states.async_set(
        "sensor.solar", state, {"device_class": "power", "unit_of_measurement": unit}
    )


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_sensors_equal_home_when_nothing_needs_correcting(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
) -> None:
    """Without a solar sensor or hybrid inverter, house and home are equal."""
    await _start_home_energy(hass, freezer, "2026-12-24 20:00:30+00:00")
    await next_poll(hass, freezer, timedelta(minutes=5))

    assert _house_power(hass) == "600"
    house_energy = hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-energy_house"))
    assert float(_home_energy(hass).state) > 0
    assert _home_energy(hass).state == house_energy.state


@pytest.mark.parametrize(
    ("clamp", "power", "expected"),
    [
        pytest.param("Generation & Battery", 1687, "2287", id="hybrid-inverter"),
        pytest.param("Generation & Battery", -500, "100", id="hybrid-charging"),
        pytest.param("Storage", 1000, "1600", id="storage"),
        pytest.param("Monitor", 1000, "600", id="monitor-is-not-a-source"),
    ],
)
async def test_house_power_counts_clamps_that_home_power_misses(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    home_power: PropertyMock,
    clamp: str,
    power: int,
    expected: str,
) -> None:
    """Hybrid inverter and storage clamps count for the house, not for home power."""
    with patch(
        "pymyenergi.client.MyenergiClient.get_power_totals",
        return_value={clamp: power},
    ):
        entry = create_mock_myenergi_config_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert _house_power(hass) == expected
    home = hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-consumption_home"))
    assert home.state == "600"


@pytest.mark.parametrize(
    ("now", "solar", "unit", "expected"),
    [
        # The recorded site: 16757 W grid, 2698 W Eddi, 2040 W from a hybrid
        # inverter, and 313 W solar, which the solar sensor replaces
        pytest.param("20:00", "2500", "W", "18599", id="watt"),
        pytest.param("20:00", "2.5", "kW", "18599", id="kilowatt"),
        pytest.param("20:00", "unavailable", "W", STATE_UNKNOWN, id="gone-by-day"),
        # Inverters often switch off at night, when there is no solar power
        pytest.param("09:00", "unavailable", "W", "16099", id="gone-at-night"),
        # Sunrise is at 14:50; an inverter can take a while to start
        pytest.param("15:35", "unavailable", "W", "16099", id="starting-up"),
        pytest.param("20:00", "2500", "VA", STATE_UNKNOWN, id="not-a-power-unit"),
        pytest.param("20:00", "nan", "W", STATE_UNKNOWN, id="not-a-number"),
        pytest.param("20:00", "inf", "W", STATE_UNKNOWN, id="infinite"),
    ],
)
async def test_house_power_uses_the_solar_sensor(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    now: str,
    solar: str,
    unit: str,
    expected: str,
) -> None:
    """House power uses the chosen solar sensor instead of myenergi's solar.

    Tests run in the US/Pacific time zone and location: 20:00 UTC is noon.
    """
    freezer.move_to(f"2026-12-24 {now}:30+00:00")
    _set_solar(hass, solar, unit)
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_POWER_SENSOR: "sensor.solar"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _house_power(hass) == expected


@pytest.mark.parametrize(
    ("clamp", "power", "expected"),
    [
        # 16559 W without these clamps
        pytest.param("Generation & Battery", 1687, "18246", id="hybrid-inverter"),
        pytest.param("Generation & Battery", -500, "16059", id="hybrid-charging"),
        pytest.param("Storage", 1000, "17559", id="storage"),
        pytest.param("Storage", -1000, "15559", id="storage-charging"),
    ],
)
async def test_solar_sensor_does_not_replace_battery_clamps(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    clamp: str,
    power: int,
    expected: str,
) -> None:
    """Hybrid inverter and storage clamps still count next to a solar sensor."""
    freezer.move_to("2026-12-24 20:00:30+00:00")
    _set_solar(hass, "2500")
    with patch(
        "pymyenergi.client.MyenergiClient.get_power_totals",
        return_value={clamp: power},
    ):
        entry = create_mock_myenergi_config_entry(
            hass, options={CONF_SOLAR_POWER_SENSOR: "sensor.solar"}
        )
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert _house_power(hass) == expected


async def test_house_energy_adds_up_corrected_power(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """House energy is made from the corrected power, not from home power.

    House goes from 18599 W to 21099 W in 5 minutes: 19849 W x 1/12 hour is
    1.654 kWh.
    next_poll adds a second, hence the wider margin.
    """
    freezer.move_to("2026-12-24 20:00:30+00:00")
    _set_solar(hass, "2500")
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_POWER_SENSOR: "sensor.solar"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    _set_solar(hass, "5000")
    await next_poll(hass, freezer, timedelta(minutes=5))

    house = hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-energy_house"))
    assert float(house.state) == pytest.approx(1.654, abs=0.01)


async def test_house_sensors_survive_a_bad_solar_value(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A solar value that is not a number gives no errors, and the next one counts."""
    freezer.move_to("2026-12-24 20:00:30+00:00")
    _set_solar(hass, "2500")
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_POWER_SENSOR: "sensor.solar"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    _set_solar(hass, "nan")
    await next_poll(hass, freezer)
    assert _house_power(hass) == STATE_UNKNOWN

    _set_solar(hass, "2500")
    await next_poll(hass, freezer)
    assert _house_power(hass) == "18599"
    assert logged_problems(caplog) == []


async def test_house_power_is_unknown_when_the_solar_sensor_does_not_exist(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """A missing solar sensor gives unknown, until it is there."""
    freezer.move_to("2026-12-24 20:00:30+00:00")
    entry = create_mock_myenergi_config_entry(
        hass, options={CONF_SOLAR_POWER_SENSOR: "sensor.solar"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _house_power(hass) == STATE_UNKNOWN

    _set_solar(hass, "2500")
    await next_poll(hass, freezer)
    assert _house_power(hass) == "18599"


# A day with 10 kWh imported, 2 exported, 3 of solar and 4 used by the Zappi
HISTORY = {
    "grid_import": 10.0,
    "grid_export": 2.0,
    "generated": 3.0,
    "device_total": 4.0,
}


async def _set_up_with_history(
    hass: HomeAssistant, history: dict, options: dict | None = None
) -> State:
    """Set up with this history of today; return `House energy today (corrected)`."""
    entry = create_mock_myenergi_config_entry(hass, options=options)
    with patch("pymyenergi.zappi.Zappi.fetch_history_data", return_value=history):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-energy_house"))


async def test_house_energy_name_says_today(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """House energy starts at zero every day, so its name says so like the others."""
    names = {state.name for state in hass.states.async_all("sensor")}
    assert "Test Site House energy today (corrected)" in names


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_is_the_balance_of_the_cloud_totals(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """House energy is import - export + solar - Zappi and Eddi: 7 kWh here."""
    house = await _set_up_with_history(hass, HISTORY)

    assert house.state == "7.0"


@pytest.mark.parametrize("site", ["zappi1"])
@pytest.mark.parametrize(
    ("clamp", "expected"),
    [
        pytest.param("None", 7, id="no-battery"),
        # Home power leaves these two out as well
        pytest.param("Storage", 7, id="storage"),
        pytest.param("Generation & Battery", 7, id="generation-and-battery"),
        pytest.param("AC Battery", 0, id="ac-battery-adds-up-power"),
    ],
)
async def test_home_energy_is_the_balance_of_the_cloud_totals(
    hass: HomeAssistant,
    mock_myenergi: None,
    clamp: str,
    expected: float,
) -> None:
    """Home energy adds up with the other totals: 10 - 2 + 3 - 4 = 7 kWh.

    Home power counts "AC Battery" clamps, and the totals do not hold those.
    """
    with patch(
        "pymyenergi.base_device.CT.name", new_callable=PropertyMock, return_value=clamp
    ):
        await _set_up_with_history(hass, HISTORY)

    assert float(_home_energy(hass).state) == expected


@pytest.mark.parametrize("site", ["zappi1"])
async def test_home_energy_ignores_the_solar_sensors(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """Home energy keeps myenergi's own solar, like Home power."""
    hass.states.async_set("sensor.roof_power", "100", {"unit_of_measurement": "W"})
    await _set_up_with_history(
        hass, HISTORY, {CONF_SOLAR_POWER_SENSOR: "sensor.roof_power"}
    )

    assert _home_energy(hass).state == "7.0"


@pytest.mark.parametrize("site", ["zappi1"])
@pytest.mark.parametrize("missing", ["grid_import", "device_total"])
async def test_house_energy_is_unknown_when_a_total_is_missing(
    hass: HomeAssistant,
    mock_myenergi: None,
    missing: str,
) -> None:
    """A balance with a part missing would be wrong, so there is none."""
    house = await _set_up_with_history(hass, {**HISTORY, missing: None})

    assert house.state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["zappi1"])
@pytest.mark.parametrize("clamp", ["AC Battery", "Storage", "Generation & Battery"])
async def test_house_energy_adds_up_power_with_a_battery_clamp(
    hass: HomeAssistant,
    mock_myenergi: None,
    clamp: str,
) -> None:
    """The cloud totals do not hold these clamps, so power is added up instead.

    A device that drops out leaves the power totals. Its clamps still count, so
    House energy does not switch method and jump.
    """
    with (
        patch("pymyenergi.client.MyenergiClient.get_power_totals", return_value={}),
        patch(
            "pymyenergi.base_device.CT.name",
            new_callable=PropertyMock,
            return_value=clamp,
        ),
    ):
        house = await _set_up_with_history(hass, HISTORY)

    assert float(house.state) == 0


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_adds_up_power_with_only_a_solar_power_sensor(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """Without the sensor's energy, the balance would leave its panels out."""
    hass.states.async_set("sensor.roof_power", "100", {"unit_of_measurement": "W"})
    house = await _set_up_with_history(
        hass, HISTORY, {CONF_SOLAR_POWER_SENSOR: "sensor.roof_power"}
    )

    assert float(house.state) == 0


@pytest.mark.parametrize("site", ["libbi1"])
async def test_house_energy_adds_up_power_with_a_libbi(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """A balance with a Libbi is not tested on a real one, so power is added up."""
    house = await _set_up_with_history(hass, HISTORY)

    assert float(house.state) == 0


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi1"])
@pytest.mark.parametrize(
    ("gone", "expected"),
    [
        pytest.param(True, "7.0", id="gone-device-is-left-out"),
        pytest.param(False, STATE_UNKNOWN, id="device-without-todays-history"),
    ],
)
async def test_house_energy_needs_todays_history_of_every_device(
    hass: HomeAssistant,
    mock_myenergi: None,
    gone: bool,
    expected: str,
) -> None:
    """A device that cannot be read makes it unknown, one that is gone does not.

    This site has two Eddis, which are the ones without history, and one Zappi.
    """
    with (
        # The site's battery clamps would end the balance
        patch(
            "pymyenergi.base_device.CT.name",
            new_callable=PropertyMock,
            return_value="None",
        ),
        patch("pymyenergi.eddi.Eddi.refresh_history_data"),
        patch("pymyenergi.eddi.Eddi.is_gone", new_callable=PropertyMock) as is_gone,
    ):
        is_gone.return_value = gone
        house = await _set_up_with_history(hass, HISTORY)

    assert house.state == expected


@pytest.mark.parametrize("site", ["zappi1"])
async def test_house_energy_is_unknown_without_the_recorder(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """Today's solar energy comes from the recorder's statistics."""
    house = await _set_up_with_history(
        hass, HISTORY, {CONF_SOLAR_ENERGY_SENSOR: "sensor.roof_energy"}
    )

    assert house.state == STATE_UNKNOWN
