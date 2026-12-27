"""Test myenergi sensors: the value each one shows.

Value tables change one field of one device in the recorded site
eddi2_harvi2_zappi2, run a poll, and read the sensor's state. One row per
value, so a changed or new mapping shows up as one failing row. They pin
today's behaviour, including choices nobody has confirmed against the myenergi
app (a missing Zappi `sta` shows "Paused", a missing `pst` shows an empty
state). Values that make the poll log an error today (None, or a code past the
end of the list) are left out; they belong to a fix thread.

The cloud does not always send every field: a clamp (CT) that is not set up,
an Eddi with no temperature probe, a Zappi that has had no charge session.
The integration must still set up, create only the sensors that make sense,
and log no warnings or errors. Known problems with missing values (#792 grid
total) are fixed in their own threads, which add their tests with the fix.

The "Last seen" sensor (#805) shows the date (`dat`) and time (`tim`) the
cloud sends with each device's status. When a device stops reporting, the
cloud keeps sending the last status, so the timestamp stops moving. Users
alert on that.
"""

import copy
from collections.abc import Iterator
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import EntityCategory
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import CONF_SOLAR_ENERGY_SENSOR
from custom_components.myenergi.const import CONF_SOLAR_POWER_SENSOR
from custom_components.myenergi.const import DOMAIN
from custom_components.myenergi.coordinator import TARIFF_SCAN_INTERVAL

from . import REMOVED
from . import async_fire_time_changed
from . import create_mock_myenergi_config_entry
from . import find_device
from . import get_entity_id
from . import load_diagnostics
from . import logged_problems
from . import mock_restore_cache_with_extra_data
from . import next_poll
from . import poll_changed_site
from . import set_up
from . import set_up_with_app_login
from . import snapshot_entities
from . import state_after_change
from . import states
from . import tariff_state
from . import unique_ids
from .account_api import OCTOPUS_GO
from .account_api import AccountApi
from .account_api import half_hour_prices
from .const import MOCK_APP_CONFIG
from .hub_api import HubApi

ZAPPI = 10000021
ZAPPI_2 = 10000321
EDDI = 10000001
ZAPPI_SERIAL = "77889900ab-10000021"


HUB = "77889900ab-hub-test_username"


@pytest.mark.parametrize(
    ("grd", "imported", "exported"),
    [
        pytest.param(11509, "11509", "0", id="importing"),
        pytest.param(-1000, "0", "1000", id="exporting"),
    ],
)
async def test_grid_power_import_and_export(
    hass: HomeAssistant,
    set_device_field,
    grd: int,
    imported: str,
    exported: str,
) -> None:
    """The hub shows grid power, and splits it into import and export.

    The grid power is the `grd` value the devices report. While importing,
    import equals grid power and export is 0. While exporting, export is the
    positive grid power and import is 0.
    """
    for serial in (ZAPPI, ZAPPI_2):
        await set_device_field(serial, "grd", grd)

    def state(key: str) -> str:
        return hass.states.get(get_entity_id(hass, "sensor", f"{HUB}-{key}")).state

    assert state("power_grid") == str(grd)
    assert state("power_import") == imported
    assert state("power_export") == exported


async def test_missing_grid_power_is_unknown(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """Without a grid power reading, import and export are unknown, not 0."""
    with patch(
        "pymyenergi.client.MyenergiClient.power_grid",
        new_callable=PropertyMock,
        return_value=None,
    ):
        await set_up(hass, mock_config_entry, load_diagnostics("eddi2_harvi2_zappi2"))

        for key in ("power_grid", "power_import", "power_export"):
            entity_id = get_entity_id(hass, "sensor", f"{HUB}-{key}")
            assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_charging_power_exists_without_a_reading(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """A charger that sends no power at startup still gets its hub sensor."""
    with patch(
        "pymyenergi.client.MyenergiClient.get_power_totals",
        return_value={"Internal Load": None, "AC Battery": None},
    ):
        await set_up(hass, mock_config_entry, load_diagnostics("eddi2_harvi2_zappi2"))

    ids = unique_ids(hass, mock_config_entry)
    assert f"{HUB}-power_charging" in ids
    assert f"{HUB}-power_battery" in ids


async def _set_up_with_zappi_clamp_1(
    hass: HomeAssistant, entry: ConfigEntry, role: str
) -> None:
    """Set up the site with clamp 1 of Zappi 2 measuring 1500 W in this role."""
    site = load_diagnostics("eddi2_harvi2_zappi2")
    zappi = find_device(site, "zappi", 10000321)
    zappi["ectt1"] = role
    zappi["ectp1"] = 1500
    await set_up(hass, entry, site)


async def test_hub_battery_power_with_a_battery_clamp(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """A clamp that measures a battery gives the hub a battery power sensor."""
    await _set_up_with_zappi_clamp_1(hass, mock_config_entry, "AC Battery")

    entity_id = get_entity_id(hass, "sensor", f"{HUB}-power_battery")
    assert hass.states.get(entity_id).state == "1500"


async def test_no_hub_battery_power_without_a_battery_clamp(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """Without a battery clamp the hub has no battery power sensor."""
    await _set_up_with_zappi_clamp_1(hass, mock_config_entry, "Internal Load")

    assert f"{HUB}-power_battery" not in unique_ids(hass, mock_config_entry)


@pytest.mark.parametrize(
    ("sta", "expected"),
    [
        pytest.param(1, "Paused", id="1"),
        pytest.param(3, "Charging", id="3"),
        pytest.param(4, "Boosting", id="4"),
        pytest.param(5, "Completed", id="5"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_zappi_status(
    hass: HomeAssistant, caplog, set_device_field, sta, expected: str
) -> None:
    """The Zappi Status sensor shows the text for each `sta` code."""
    state = await state_after_change(
        hass, caplog, set_device_field, "sensor", ZAPPI, "status", "sta", sta
    )
    assert state == expected


@pytest.mark.parametrize(
    ("zsh", "state"),
    [
        pytest.param(1, "EV disconnected", id="1"),
        pytest.param(4, "Waiting for surplus", id="4"),
        pytest.param(10, "EV is full", id="10"),
        pytest.param(6, STATE_UNKNOWN, id="no-text"),
        pytest.param(999, STATE_UNKNOWN, id="unnamed"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_zappi_status_detailed(
    hass: HomeAssistant, set_device_field, zsh: int, state: str
) -> None:
    """Status detailed shows the myenergi app's name for `zsh`, and only that."""
    await set_device_field(ZAPPI, "zsh", zsh)

    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-status_detailed")
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize(
    ("field", "key"),
    [("sbk", "smart_boost_amount"), ("tbk", "boost_amount")],
)
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(12, "12", id="amount"),
        pytest.param(-1, STATE_UNKNOWN, id="minus-one-is-unknown"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_zappi_boost_amounts(
    hass: HomeAssistant, caplog, set_device_field, field, key, value, expected: str
) -> None:
    """The boost amount sensors show kWh, and unknown when no amount is set.

    The cloud (and pymyenergi) use -1 for "no amount", which must not show as
    an energy of -1 kWh.
    """
    state = await state_after_change(
        hass, caplog, set_device_field, "sensor", ZAPPI, key, field, value
    )
    assert state == expected


@pytest.mark.parametrize(
    ("pst", "expected"),
    [
        pytest.param("A", "EV Disconnected", id="A"),
        pytest.param("B1", "EV Connected", id="B1"),
        pytest.param("B2", "Waiting for EV", id="B2"),
        pytest.param("C1", "EV ready to charge", id="C1"),
        pytest.param("C2", "Charging", id="C2"),
        pytest.param("F", "Fault", id="F"),
        pytest.param("U", STATE_UNKNOWN, id="U"),
        pytest.param(None, STATE_UNKNOWN, id="None"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
        pytest.param("", STATE_UNKNOWN, id="empty"),
    ],
)
async def test_zappi_plug_status(
    hass: HomeAssistant, caplog, set_device_field, pst, expected: str
) -> None:
    """The Zappi Plug status sensor shows the text for each `pst` code."""
    state = await state_after_change(
        hass, caplog, set_device_field, "sensor", ZAPPI, "plug_status", "pst", pst
    )
    assert state == expected


@pytest.mark.parametrize(
    ("sta", "expected"),
    [
        pytest.param(1, "Paused", id="1"),
        pytest.param(3, "Diverting", id="3"),
        pytest.param(4, "Boosting", id="4"),
        pytest.param(5, "Max temp reached", id="5"),
        pytest.param(6, "Stopped", id="6"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_eddi_status(
    hass: HomeAssistant, caplog, set_device_field, sta, expected: str
) -> None:
    """The Eddi Status sensor shows the text for each `sta` code."""
    state = await state_after_change(
        hass, caplog, set_device_field, "sensor", EDDI, "status", "sta", sta
    )
    assert state == expected


@pytest.mark.parametrize(
    ("serial", "key", "field", "value", "expected"),
    [
        pytest.param(ZAPPI, "status", "sta", 0, STATE_UNKNOWN, id="zappi-sta-0"),
        pytest.param(ZAPPI, "status", "sta", 2, STATE_UNKNOWN, id="zappi-sta-2"),
        pytest.param(ZAPPI, "status", "sta", 21, STATE_UNKNOWN, id="zappi-sta-21"),
        pytest.param(ZAPPI, "plug_status", "pst", "X", STATE_UNKNOWN, id="zappi-pst"),
        pytest.param(
            ZAPPI,
            "num_phases",
            "phaseSetting",
            "TWO_PHASE",
            STATE_UNKNOWN,
            id="zappi-phases",
        ),
        pytest.param(EDDI, "status", "sta", 0, STATE_UNKNOWN, id="eddi-sta-0"),
        pytest.param(EDDI, "status", "sta", 2, STATE_UNKNOWN, id="eddi-sta-2"),
        pytest.param(EDDI, "status", "sta", 21, STATE_UNKNOWN, id="eddi-sta-21"),
    ],
)
async def test_unknown_code_shows_as_unknown(
    hass: HomeAssistant, set_device_field, serial, key, field, value, expected: str
) -> None:
    """A code without a name shows as unknown, never as another state."""
    await set_device_field(serial, field, value)

    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{serial}-{key}")
    assert hass.states.get(entity_id).state == expected


@pytest.mark.parametrize("site", ["libbi1"])
async def test_unknown_libbi_status_shows_as_unknown(
    hass: HomeAssistant, set_device_field
) -> None:
    """The same for the Libbi."""
    await set_device_field(10000041, "sta", 99)

    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000041-status")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["libbi1"])
async def test_missing_libbi_status_is_unknown(
    hass: HomeAssistant, set_device_field
) -> None:
    """A Libbi that sends no status is not shown as "On"."""
    await set_device_field(10000041, "sta", REMOVED)

    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000041-status")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["zappi1__ct6_missing"])
async def test_zappi_without_ct6(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A three-phase Zappi whose API leaves out clamp 6 (#786) sets up cleanly.

    Clamps 4 and 5 get a power sensor, clamp 6 does not.
    """
    ids = unique_ids(hass, init_integration)
    assert "77889900ab-10000221-ct4.power" in ids
    assert "77889900ab-10000221-ct5.power" in ids
    assert "77889900ab-10000221-ct6.power" not in ids
    assert logged_problems(caplog) == []


async def test_zappi_with_unused_ct4_to_ct6(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """Clamps 4 to 6 set to "None" get no sensors, and nothing is logged.

    In eddi2_harvi2_zappi2 Zappi 2 has no clamps on 4 to 6 and Zappi 1 has three.
    """
    ids = unique_ids(hass, init_integration)
    for clamp in (4, 5, 6):
        assert f"77889900ab-10000021-ct{clamp}.power" in ids
        assert f"77889900ab-10000321-ct{clamp}.power" not in ids
    assert logged_problems(caplog) == []


@pytest.mark.parametrize("unplugged", [127, REMOVED], ids=["no-probe", "left-out"])
async def test_eddi_probe_unplugged_while_running(
    hass: HomeAssistant, set_device_field, unplugged: object
) -> None:
    """A probe that is no longer there shows unknown, not -1 °C, until it is back."""
    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000002-temp_1")
    assert hass.states.get(entity_id).state == "48"

    await set_device_field(10000002, "tp1", unplugged)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    await set_device_field(10000002, "tp1", 50)
    assert hass.states.get(entity_id).state == "50"


async def test_eddi_without_temperature_probes(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """An Eddi without temperature probes gets no temperature sensors.

    Eddi 2 sends no temperatures; Eddi 1 sends 127, meaning no probe fitted.
    """
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    probes = find_device(data, "eddi", 10000002)
    del probes["tp1"], probes["tp2"]

    await set_up(hass, mock_config_entry, data)

    ids = unique_ids(hass, mock_config_entry)
    assert "77889900ab-10000002-temp_1" not in ids
    assert "77889900ab-10000002-temp_2" not in ids
    assert "77889900ab-10000001-temp_1" not in ids
    assert "77889900ab-10000001-temp_2" not in ids
    assert logged_problems(caplog) == []


async def test_zappi_without_charge_session(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """A Zappi that sends no session energy (`che`) still sets up without errors."""
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    del find_device(data, "zappi", 10000321)["che"]

    await set_up(hass, mock_config_entry, data)

    assert logged_problems(caplog) == []


@pytest.mark.parametrize(
    ("serial", "before", "after"),
    [
        (10000021, "Grid", "None"),  # a clamp is taken out of use
        (10000321, "None", "Grid"),  # a clamp is put to use
    ],
)
async def test_clamp_role_changes_while_running(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    serial: int,
    before: str,
    after: str,
) -> None:
    """Changing a clamp's role in the app causes no errors before a restart.

    Sensors are created at setup, so a clamp that was put to use only gets its
    sensor after a restart. That is accepted. The poll must still succeed and
    log nothing.
    """
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    zappi = find_device(data, "zappi", serial)
    assert zappi["ectt4"] == before
    zappi["ectt4"] = after

    await poll_changed_site(hass, freezer, data)

    assert init_integration.state is ConfigEntryState.LOADED
    assert STATE_UNAVAILABLE not in states(hass, init_integration).values()
    assert logged_problems(caplog) == []


async def test_sensor_comes_back_after_missing_value(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
) -> None:
    """A sensor whose value goes missing shows it again once it is back (#747, #813).

    While the cloud leaves the value out the sensor is unknown, which is how
    Home Assistant shows a value it doesn't have. It never stays unavailable.
    """
    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000021-charge_added")
    value = hass.states.get(entity_id).state
    assert value != STATE_UNAVAILABLE

    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    del find_device(data, "zappi", 10000021)["che"]
    await poll_changed_site(hass, freezer, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN
    await poll_changed_site(hass, freezer, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    await poll_changed_site(hass, freezer, load_diagnostics("eddi2_harvi2_zappi2"))
    assert hass.states.get(entity_id).state == value
    assert logged_problems(caplog) == []


async def test_timestamp_follows_device_status(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, init_integration: ConfigEntry
) -> None:
    """The sensor shows dat/tim as a UTC timestamp and only changes when they do.

    A poll with the same status keeps last_changed, so an automation can see
    that the device stopped reporting. A missing time shows as unknown.
    """
    entity_id = get_entity_id(
        hass, "sensor", f"77889900ab-{ZAPPI}-device_data_timestamp"
    )
    first = hass.states.get(entity_id)
    assert first.state == "2025-01-17T13:36:15+00:00"

    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    await poll_changed_site(hass, freezer, data)
    assert hass.states.get(entity_id).last_changed == first.last_changed

    find_device(data, "zappi", ZAPPI)["tim"] = "13:37:15"
    await poll_changed_site(hass, freezer, data)
    assert hass.states.get(entity_id).state == "2025-01-17T13:37:15+00:00"

    del find_device(data, "zappi", ZAPPI)["tim"]
    await poll_changed_site(hass, freezer, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("cmt", "state"),
    [
        pytest.param(0, "Sending", id="waiting"),
        pytest.param(12, "Sending", id="attempt-12"),
        pytest.param(253, "Failed", id="failed"),
        pytest.param(254, "Done", id="done"),
        pytest.param(255, STATE_UNKNOWN, id="no-command-yet"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
@pytest.mark.parametrize("serial", [ZAPPI, EDDI])
async def test_last_command(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    serial: int,
    cmt,
    state: str,
) -> None:
    """The "Last command" sensor tells what became of the last command (`cmt`)."""
    await set_device_field(serial, "cmt", cmt)

    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{serial}-command_status")
    assert hass.states.get(entity_id).state == state


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every sensor entity of the recorded site has the expected details and state."""
    # The start of the day is in the snapshot
    freezer.move_to("2026-12-24 20:00:30+00:00")
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SENSOR
    )


@pytest.fixture
def libbi_charge_target():
    """Give the Libbi a charge target (kWh); the real one needs an app login."""
    with patch(
        "pymyenergi.libbi.Libbi.charge_target",
        new_callable=PropertyMock,
        return_value=12.88,
    ):
        yield


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.usefixtures("libbi_charge_target")
@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_entities(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every sensor entity of the Libbi site has the expected details and state."""
    # The start of the day is in the snapshot
    freezer.move_to("2026-12-24 20:00:30+00:00")
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SENSOR
    )


TODAY = date(2026, 12, 23)
TOMORROW = TODAY + timedelta(days=1)

ALL_DAYS_AT_36_PENCE = [
    {
        "days": [0, 1, 2, 3, 4, 5, 6],
        "energySetupId": "es-1",
        "tariffs": [{"fromMinutes": 0, "toMinutes": 1440, "price": 36}],
    }
]


def _every_day(*bands: tuple[int, int, int]) -> list[dict]:
    """A schedule for every day: (from hour, to hour, price in cents) bands."""
    return [
        {
            "days": [0, 1, 2, 3, 4, 5, 6],
            "energySetupId": "es-1",
            "tariffs": [
                {"fromMinutes": start * 60, "toMinutes": end * 60, "price": price}
                for start, end, price in bands
            ],
        }
    ]


async def _set_up_schedule(hass, freezer, account_api, schedules, when) -> None:
    """Set up with a saved schedule, at a time in December 2026."""
    account_api.schedules = schedules
    freezer.move_to(datetime(2026, 12, *when, tzinfo=dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)


NIGHT_RATE = _every_day((0, 7, 7), (7, 23, 25), (23, 24, 7))


@pytest.mark.parametrize(
    ("key", "state", "start", "end"),
    [
        ("import_price", "0.25", "27T07:00", "27T23:00"),
        ("next_price", "0.07", "27T23:00", "28T07:00"),
        ("lowest_price_today", "0.07", "27T23:00", "28T07:00"),
        ("highest_price_today", "0.25", "27T07:00", "27T23:00"),
        ("average_price_today", "0.19", "27T00:00", "28T00:00"),
    ],
)
async def test_price_periods_of_a_time_of_use_tariff(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    key: str,
    state: str,
    start: str,
    end: str,
) -> None:
    """Price sensors show whole price periods, also across midnight."""
    await _set_up_schedule(hass, freezer, account_api, NIGHT_RATE, (27, 12))

    sensor = tariff_state(hass, key)

    assert sensor.state == state
    assert sensor.attributes["start"] == f"2026-12-{start}:00-08:00"
    assert sensor.attributes["end"] == f"2026-12-{end}:00-08:00"


@pytest.mark.parametrize(
    ("hour", "start"),
    [
        pytest.param(3, "02:00", id="current"),
        pytest.param(10, "12:00", id="next"),
        pytest.param(15, "12:00", id="last-when-all-passed"),
    ],
)
async def test_lowest_price_that_occurs_twice_a_day(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    hour: int,
    start: str,
) -> None:
    """The cheapest period shown is the current or next one, else the last."""
    schedules = _every_day(
        (0, 2, 25), (2, 4, 7), (4, 12, 25), (12, 14, 7), (14, 24, 25)
    )
    await _set_up_schedule(hass, freezer, account_api, schedules, (27, hour))

    sensor = tariff_state(hass, "lowest_price_today")

    assert sensor.attributes["start"] == f"2026-12-27T{start}:00-08:00"


@pytest.mark.parametrize(
    ("key", "state"),
    [
        ("import_price", "0.36"),
        ("next_price", STATE_UNKNOWN),
        ("lowest_price_today", "0.36"),
        ("highest_price_today", "0.36"),
    ],
)
async def test_price_that_never_changes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    key: str,
    state: str,
) -> None:
    """A single rate has no start or end, and no next price."""
    await _set_up_schedule(hass, freezer, account_api, ALL_DAYS_AT_36_PENCE, (27, 12))

    sensor = tariff_state(hass, key)

    assert sensor.state == state
    assert sensor.attributes["start"] is None
    assert sensor.attributes["end"] is None


@pytest.mark.parametrize(
    ("flexible", "schedules", "kind"),
    [
        pytest.param("False", ALL_DAYS_AT_36_PENCE, "single", id="one-price"),
        pytest.param("False", NIGHT_RATE, "time_of_use", id="two-prices"),
        pytest.param("True", [], "dynamic", id="flexible"),
    ],
)
async def test_tariff_type(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    flexible: str,
    schedules: list,
    kind: str,
) -> None:
    """Energy tariff says which of the three contract types the account has."""
    account_api.current_provider = {
        **account_api.current_provider,
        "isFlexible": flexible,
    }
    account_api.schedules = schedules

    await set_up_with_app_login(hass)

    attributes = tariff_state(hass, "energy_tariff").attributes
    assert attributes["tariff_type"] == kind
    removed = {"schedules", "schedule_count", "is_economy", "is_flexible"}
    assert not removed & set(attributes)
    price = tariff_state(hass, "import_price").attributes
    assert not {"schedules", "tariff_type"} & set(price)


@pytest.mark.parametrize(
    ("currency", "options", "unit"),
    [
        pytest.param("GBP", {}, "GBP/kWh", id="pounds"),
        pytest.param("EUR", {}, "EUR/kWh", id="euro"),
        pytest.param("EUR", {"price_unit": "cents"}, "EUR/kWh", id="old-cents-option"),
    ],
)
async def test_import_price_unit(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    currency: str,
    options: dict,
    unit: str,
) -> None:
    """Import Price is per kWh in the currency set in Home Assistant.

    myenergi sends pence or cents. An option stored by an older version that
    asked for those is ignored.
    """
    hass.config.currency = currency
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(
        hass, data=MOCK_APP_CONFIG, options=options
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = tariff_state(hass, "import_price")
    assert price.state == "0.36"
    assert price.attributes["unit_of_measurement"] == unit
    # Without it Home Assistant keeps no statistics of the price
    assert price.attributes["state_class"] == "measurement"


async def test_import_price_of_a_dynamic_tariff(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Without a saved schedule, Import price is myenergi's price of this half hour.

    It is passed on unchanged and follows the half hours, also past midnight.
    """
    today = date(2026, 12, 23)
    tomorrow = today + timedelta(days=1)
    account_api.prices = {
        today.isoformat(): half_hour_prices(today, 14.001),
        tomorrow.isoformat(): half_hour_prices(tomorrow, 2.793),
    }
    freezer.move_to(datetime.combine(today, time(23, 10), dt_util.DEFAULT_TIME_ZONE))

    await set_up_with_app_login(hass)

    price = tariff_state(hass, "import_price")
    assert price.state == "0.14047"
    assert price.attributes["start"] == "2026-12-23T23:00:00-08:00"
    assert price.attributes["end"] == "2026-12-23T23:30:00-08:00"

    for moment, expected in (
        (datetime.combine(today, time(23, 30, 5)), "0.14048"),
        (datetime.combine(tomorrow, time(0, 0, 5)), "0.02793"),
    ):
        freezer.move_to(moment.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert tariff_state(hass, "import_price").state == expected


async def test_import_price_unknown_when_the_price_read_fails(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A failing price read leaves the supplier and tariff available."""
    account_api.price_error = MyenergiException(500)

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "unknown"
    assert tariff_state(hass, "energy_tariff").state == "Standard Variable"


async def test_saved_schedule_needs_no_price_read(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """With a saved schedule the half-hour prices are not asked for."""
    account_api.schedules = ALL_DAYS_AT_36_PENCE

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "0.36"
    paths = [path for _, path in account_api.requests]
    assert not [path for path in paths if path.endswith("GetBestPriceIntervalsGraph")]


async def test_import_price_when_only_tomorrows_read_fails(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """A failing read of tomorrow's prices keeps today's."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): half_hour_prices(today, 14.001)}
    account_api.price_error = MyenergiException(500)
    account_api.price_error_day = "2026-12-24"
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "0.14025"


async def test_import_price_when_tomorrow_is_not_published_at_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Without prices for tomorrow, today's are shown, and the new day's are asked for.

    After midnight the price is read at the half-hour change, without waiting
    for the hourly refresh.
    """
    today = date(2026, 12, 23)
    tomorrow = today + timedelta(days=1)
    account_api.prices = {today.isoformat(): half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(23, 40), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    assert tariff_state(hass, "import_price").state == "0.14048"

    account_api.prices[tomorrow.isoformat()] = half_hour_prices(tomorrow, 2.793)
    freezer.move_to(
        datetime.combine(tomorrow, time(0, 0, 5), dt_util.DEFAULT_TIME_ZONE)
    )
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert tariff_state(hass, "import_price").state == "0.02793"


def _price_reads(account_api: AccountApi) -> int:
    """Return how often half-hour prices were asked for."""
    return sum("GetBestPriceIntervalsGraph" in path for _, path in account_api.requests)


async def _pass_midnight(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Move on to the first half hour of 24 December."""
    freezer.move_to(
        datetime.combine(TOMORROW, time(0, 0, 5), dt_util.DEFAULT_TIME_ZONE)
    )
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_missing_prices_are_asked_for_without_the_import_price(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """The other prices do not depend on an entity that the user disabled."""
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        "77889900ab-test_username-import_price",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    account_api.prices = {TODAY.isoformat(): half_hour_prices(TODAY, 14.001)}
    freezer.move_to(datetime.combine(TODAY, time(23, 40), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    reads = _price_reads(account_api)

    account_api.prices[TOMORROW.isoformat()] = half_hour_prices(TOMORROW, 2.793)
    await _pass_midnight(hass, freezer)

    assert tariff_state(hass, "highest_price_today").state == "0.0284"
    # Once, for the new day and the day after it
    assert _price_reads(account_api) == reads + 2


async def test_a_saved_schedule_is_not_read_again_at_the_half_hour(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """A schedule holds every day, so the half hour needs no request."""
    account_api.schedules = _every_day((0, 7, 7))
    freezer.move_to(datetime.combine(TODAY, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    account_api.requests.clear()

    # 07:00 to midnight has no price in this schedule
    freezer.move_to(datetime.combine(TODAY, time(12, 30, 6), dt_util.DEFAULT_TIME_ZONE))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert account_api.requests == []


async def _pass_half_hour(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Move the clock just past 12:30 and run what is due."""
    freezer.move_to(datetime.combine(TODAY, time(12, 30, 6), dt_util.DEFAULT_TIME_ZONE))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_no_prices_are_asked_for_when_every_tariff_entity_is_disabled(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """An app login used only for a Libbi makes no requests each half hour."""
    registry = er.async_get(hass)
    for platform, key in [("binary_sensor", "tomorrow_prices")] + [
        ("sensor", key)
        for key in (
            "energy_supplier",
            "energy_tariff",
            "import_price",
            "next_price",
            "lowest_price_today",
            "highest_price_today",
            "average_price_today",
        )
    ]:
        registry.async_get_or_create(
            platform,
            DOMAIN,
            f"77889900ab-test_username-{key}",
            disabled_by=er.RegistryEntryDisabler.USER,
        )
    freezer.move_to(datetime.combine(TODAY, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    account_api.requests.clear()

    await _pass_half_hour(hass, freezer)

    assert account_api.requests == []


async def test_a_known_price_is_not_read_again_at_the_half_hour(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """The hourly read is enough while the price of now is known."""
    account_api.prices = {TODAY.isoformat(): half_hour_prices(TODAY, 14.001)}
    freezer.move_to(datetime.combine(TODAY, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    account_api.requests.clear()

    await _pass_half_hour(hass, freezer)

    assert account_api.requests == []


async def test_the_tariff_of_the_polled_hub_is_read(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """An account with two hubs shows the prices of this one, not of the first."""
    other = {**account_api.hub, "hubId": "other", "serialNo": "99999999"}
    account_api.hub["serialNo"] = "test_username"
    account_api.hubs = [other, account_api.hub]

    await set_up_with_app_login(hass)

    assert account_api.hub_ids == {str(account_api.hub["hubId"])}


async def test_import_price_keeps_known_prices_when_a_later_read_fails(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Prices read before are used when the hourly price read fails."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.price_error = MyenergiException(500)
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "import_price").state == "0.14027"


async def test_import_price_keeps_known_prices_when_a_later_reply_is_empty(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """An empty reply for a day does not remove prices already read."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.prices = {}
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "import_price").state == "0.14027"


@pytest.mark.parametrize("error", [None, MyenergiException(500)])
async def test_import_price_drops_known_prices_when_the_tariff_changes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    error: Exception | None,
) -> None:
    """Prices of the previous tariff are not shown for the new one."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.current_provider = OCTOPUS_GO
    account_api.prices = {}
    account_api.price_error = error
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_tariff").state == "Intelligent Octopus Go"
    assert tariff_state(hass, "import_price").state == "unknown"


async def _set_up_at(hass, freezer, account_api, moment: time) -> None:
    """Set up at a time of 23 Dec 2026, with prices for that day and the next."""
    account_api.prices = {
        TODAY.isoformat(): half_hour_prices(TODAY, 14.001),
        TOMORROW.isoformat(): half_hour_prices(TOMORROW, 2.793),
    }
    freezer.move_to(datetime.combine(TODAY, moment, dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)


@pytest.mark.parametrize(
    ("key", "state", "start"),
    [
        ("next_price", "0.14026", "2026-12-23T12:30:00-08:00"),
        ("lowest_price_today", "0.14001", "2026-12-23T00:00:00-08:00"),
        ("highest_price_today", "0.14048", "2026-12-23T23:30:00-08:00"),
        ("average_price_today", "0.140245", "2026-12-23T00:00:00-08:00"),
    ],
)
async def test_price_forecast_sensors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    key: str,
    state: str,
    start: str,
) -> None:
    """Next, lowest, highest and average price come from myenergi's half hours."""
    await _set_up_at(hass, freezer, account_api, time(12, 10))

    sensor = tariff_state(hass, key)

    assert sensor.state == state
    assert sensor.attributes["unit_of_measurement"] == "EUR/kWh"
    assert sensor.attributes.get("start") == start


async def test_price_sensors_follow_the_clock_past_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """The next price can be tomorrow's, and at midnight tomorrow becomes today."""
    await _set_up_at(hass, freezer, account_api, time(23, 40))
    assert tariff_state(hass, "next_price").state == "0.02793"

    await _pass_midnight(hass, freezer)

    assert tariff_state(hass, "next_price").state == "0.02794"
    assert tariff_state(hass, "highest_price_today").state == "0.0284"


@pytest.mark.parametrize(
    "key",
    [
        "next_price",
        "lowest_price_today",
        "highest_price_today",
        "average_price_today",
    ],
)
async def test_price_forecast_unknown_without_prices(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi, key: str
) -> None:
    """Without prices the forecast sensors are unknown."""
    await set_up_with_app_login(hass)

    assert tariff_state(hass, key).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("sbh", "sbm", "state"),
    [
        (7, 0, "07:00"),
        (23, 45, "23:45"),
        (0, 0, "00:00"),
        (-1, -1, STATE_UNKNOWN),
        (REMOVED, 0, STATE_UNKNOWN),
        (7, REMOVED, STATE_UNKNOWN),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_zappi_smart_boost_ready_by(
    hass: HomeAssistant, set_device_field, sbh, sbm, state: str
) -> None:
    """The sensor shows when the smart boost must be finished, from `sbh`/`sbm`."""
    await set_device_field(ZAPPI, "sbh", sbh)
    await set_device_field(ZAPPI, "sbm", sbm)

    entity_id = get_entity_id(
        hass, "sensor", f"77889900ab-{ZAPPI}-smart_boost_ready_by"
    )
    assert hass.states.get(entity_id).state == state


async def test_eddi_plus_external_clamps(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """An Eddi+ gets a power sensor for each clamp 4 to 6 that is set up (#808)."""
    site = load_diagnostics("eddi2_harvi2_zappi2")
    eddi = find_device(site, "eddi", 10000001)
    eddi |= {"ectt4": "Grid", "ectp4": 572, "ectt5": "Grid", "ectp5": 510}
    eddi["ectt6"] = "None"

    await set_up(hass, mock_config_entry, site)

    for clamp, power in ((4, "572"), (5, "510")):
        entity_id = get_entity_id(
            hass, "sensor", f"77889900ab-10000001-ct{clamp}.power"
        )
        state = hass.states.get(entity_id)
        assert state.state == power
        assert state.name == f"Test Eddi 1 CT{clamp} grid power"
    assert "77889900ab-10000001-ct6.power" not in unique_ids(hass, mock_config_entry)


async def test_unused_ct1_to_ct3_get_no_sensor(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A new install gets no sensor for clamps 1 to 3 that are set to "None".

    In eddi2_harvi2_zappi2 Eddi 1 only uses clamp 1.
    """
    ids = unique_ids(hass, init_integration)
    assert "77889900ab-10000001-ct1.power" in ids
    assert "77889900ab-10000001-ct2.power" not in ids
    assert "77889900ab-10000001-ct3.power" not in ids
    assert logged_problems(caplog) == []


async def test_clamp_without_a_reading_gets_a_sensor(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """A clamp that is set up gets a sensor, also when it measures nothing.

    On a single-phase Zappi clamp 2 can be the grid. The cloud leaves the power
    of a clamp out when it is zero.
    """
    site = load_diagnostics("eddi2_harvi2_zappi2")
    zappi = find_device(site, "zappi", 10000321)
    zappi["ectt2"] = "Grid"
    zappi.pop("ectp2")

    await set_up(hass, mock_config_entry, site)

    assert "77889900ab-10000321-ct2.power" in unique_ids(hass, mock_config_entry)


async def test_clamp_set_up_later_gets_a_sensor_after_a_reload(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """A user who first gives a clamp a type later only has to reload."""
    site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, site)
    assert "77889900ab-10000001-ct2.power" not in unique_ids(hass, mock_config_entry)

    eddi = find_device(site, "eddi", 10000001)
    eddi["ectt2"] = "Generation"
    eddi["ectp2"] = 640
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await set_up(hass, mock_config_entry, site)

    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000001-ct2.power")
    assert hass.states.get(entity_id).state == "640"


async def test_existing_sensor_of_an_unused_clamp_stays(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """An install that already has a sensor for an unused clamp keeps it working.

    Its name leaves out myenergi's "None".
    """
    unique_id = "77889900ab-10000001-ct2.power"
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, unique_id, config_entry=mock_config_entry
    )

    await set_up(hass, mock_config_entry, load_diagnostics("eddi2_harvi2_zappi2"))

    entity_id = get_entity_id(hass, "sensor", unique_id)
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    assert er.async_get(hass).async_get(entity_id).original_name == "CT2 power"


# Figures about the whole house: every device sends the same ones as the hub
HOUSE_SENSORS = {
    "eddi2_harvi2_zappi2": {
        "10000021-power-ct_grid": "Grid power",
        "10000021-ct_grid": "Grid net energy today",
    },
    "libbi1": {
        "10000041-grid_import": "Grid import energy today",
        "10000041-grid_export": "Grid export energy today",
        "10000041-generated": "Solar generation energy today",
    },
}


@pytest.mark.parametrize("site", HOUSE_SENSORS)
async def test_house_figures_are_only_on_the_hub(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    site: str,
) -> None:
    """A new install gets no second grid or solar sensor on a device."""
    await set_up(hass, mock_config_entry, load_diagnostics(site))

    ids = unique_ids(hass, mock_config_entry)
    assert "77889900ab-hub-test_username-power_grid" in ids
    assert "77889900ab-hub-test_username-energy_imported" in ids
    assert ids.isdisjoint(f"77889900ab-{key}" for key in HOUSE_SENSORS[site])


@pytest.mark.parametrize("site", HOUSE_SENSORS)
async def test_existing_house_sensors_on_a_device_stay(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    site: str,
) -> None:
    """An install that already has these sensors keeps them, as they may be in use."""
    registry = er.async_get(hass)
    for key in HOUSE_SENSORS[site]:
        registry.async_get_or_create(
            "sensor", DOMAIN, f"77889900ab-{key}", config_entry=mock_config_entry
        )

    await set_up(hass, mock_config_entry, load_diagnostics(site))

    for key, name in HOUSE_SENSORS[site].items():
        entity_id = get_entity_id(hass, "sensor", f"77889900ab-{key}")
        assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
        assert registry.async_get(entity_id).original_name == name


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize(
    ("clamp_type", "key", "name"),
    [
        ("Internal Load", "ct_internal_load", "Internal load energy today"),
        ("Storage", "ct_storage", "Storage energy today"),
        ("Monitor", "ct_monitor", "Monitor energy today"),
        ("AC Battery", "ct_ac_battery", "Battery net energy today"),
        (
            "Generation & Battery",
            "ct_generation_&_battery",
            "Generation & battery net energy today",
        ),
    ],
)
async def test_clamp_energy_is_not_created(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    clamp_type: str,
    key: str,
    name: str,
    existing: bool,
) -> None:
    """The cloud never sends the energy of a clamp, so only existing sensors stay."""
    unique_id = f"77889900ab-10000321-{key}"
    if existing:
        er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, unique_id, config_entry=mock_config_entry
        )
    site = load_diagnostics("eddi2_harvi2_zappi2")
    find_device(site, "zappi", 10000321)["ectt4"] = clamp_type

    await set_up(hass, mock_config_entry, site)

    names = {
        entry.original_name
        for entry in er.async_entries_for_config_entry(
            er.async_get(hass), mock_config_entry.entry_id
        )
        if entry.unique_id == unique_id
    }
    assert names == ({name} if existing else set())


@pytest.mark.parametrize(
    ("clamp_type", "name"),
    [("AC Battery", "CT2 battery power"), ("DCPV", "CT2 DCPV power")],
)
async def test_clamp_name_mentions_dc_but_not_ac(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    clamp_type: str,
    name: str,
) -> None:
    """Clamps measure AC unless the name says DC, so "AC" adds nothing."""
    site = load_diagnostics("eddi2_harvi2_zappi2")
    find_device(site, "zappi", 10000321)["ectt2"] = clamp_type

    await set_up(hass, mock_config_entry, site)

    names = {state.name for state in hass.states.async_all("sensor")}
    assert f"Test Zappi 2 {name}" in names


async def test_battery_total_of_a_harvi_is_called_battery_power(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """The total of the battery clamps has the same name as on the hub."""
    site = load_diagnostics("harvi1_zappi1")
    find_device(site, "harvi", 10000111)["ectt2"] = "AC Battery"

    await set_up(hass, mock_config_entry, site)

    names = {state.name for state in hass.states.async_all("sensor")}
    assert "Test Harvi 1 Battery power" in names


@pytest.mark.parametrize(
    ("pst", "sta", "zsh", "state"),
    [
        pytest.param("A", 1, 1, "Disconnected", id="no-car"),
        pytest.param("A", 4, 1, "Disconnected", id="no-car-boost-flag"),
        pytest.param("B1", 1, 53, "Paused", id="connected"),
        pytest.param("B2", 3, 8, "Paused", id="waiting-for-ev"),
        pytest.param("C1", 1, 4, "Paused", id="ready"),
        pytest.param("C2", 3, 12, "Charging", id="charging"),
        pytest.param("C2", 4, 12, "Charging", id="boosting"),
        pytest.param("B2", 5, 10, "Completed", id="full"),
        pytest.param("F", 1, 12, "Fault", id="plug-fault"),
        pytest.param("B1", 1, 29, "Fault", id="rcd-tripped"),
        pytest.param("A", 1, 58, "Fault", id="fault-without-car"),
        pytest.param("X", 3, 12, STATE_UNKNOWN, id="unknown-plug"),
        pytest.param(REMOVED, 3, 12, STATE_UNKNOWN, id="missing-plug"),
        pytest.param("B1", 2, 9, STATE_UNKNOWN, id="unknown-sta"),
        pytest.param("B1", REMOVED, 9, STATE_UNKNOWN, id="missing-sta"),
    ],
)
async def test_zappi_combined_status(
    hass: HomeAssistant, set_device_field, pst, sta, zsh: int, state: str
) -> None:
    """Status sums up the plug and the charger in one of five states."""
    await set_device_field(ZAPPI, "pst", pst)
    await set_device_field(ZAPPI, "sta", sta)
    await set_device_field(ZAPPI, "zsh", zsh)

    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-overall_status")
    assert hass.states.get(entity_id).state == state


@pytest.mark.parametrize("site", ["libbi1"])
@pytest.mark.parametrize(
    ("sta", "state"),
    [
        pytest.param(0, "Stopped", id="off"),
        pytest.param(1, "Idle", id="on"),
        pytest.param(2, "Full", id="battery-full"),
        pytest.param(4, "Idle", id="idle"),
        pytest.param(5, "Charging", id="charging"),
        pytest.param(6, "Discharging", id="discharging"),
        pytest.param(7, "Charging", id="scheduled-charge"),
        pytest.param(8, "Discharging", id="scheduled-discharge"),
        pytest.param(11, "Stopped", id="stopped"),
        pytest.param(51, "Charging", id="boosting"),
        pytest.param(101, "Empty", id="empty"),
        pytest.param(104, "Full", id="full"),
        pytest.param(106, "Fault", id="grid-ct-lost"),
        pytest.param(160, "Fault", id="overload"),
        pytest.param(232, "Fault", id="sci-fault"),
        pytest.param(190, "Maintenance", id="calibrating"),
        pytest.param(233, "Maintenance", id="soc-recovery"),
        pytest.param(253, "Maintenance", id="upgrading"),
        pytest.param(99, STATE_UNKNOWN, id="unnamed"),
        pytest.param(155, STATE_UNKNOWN, id="unnamed-between-faults"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_libbi_combined_status(
    hass: HomeAssistant, set_device_field, sta, state: str
) -> None:
    """The Libbi Status sums up `sta` in a few states."""
    await set_device_field(10000041, "sta", sta)

    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000041-overall_status")
    assert hass.states.get(entity_id).state == state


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


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2", "libbi1", "zappi1"])
async def test_power_and_energy_sensors_are_not_diagnostic(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """Every power and energy sensor is a regular sensor, except one per clamp."""
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    measured = (SensorDeviceClass.POWER, SensorDeviceClass.ENERGY)
    entities = [
        entity
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.original_device_class in measured
        # The sensor of one clamp is diagnostic
        and not entity.unique_id.endswith(".power")
    ]
    assert entities
    assert [e.entity_id for e in entities if e.entity_category is not None] == []


@pytest.mark.parametrize("site", ["zappi1"])
async def test_existing_diagnostic_power_sensor_becomes_regular(
    hass: HomeAssistant,
    mock_myenergi: None,
) -> None:
    """An install that has the sensor as diagnostic gets a regular one."""
    entry = create_mock_myenergi_config_entry(hass)
    registry = er.async_get(hass)
    existing = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{HUB}-power_grid",
        config_entry=entry,
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    updated = registry.async_get(existing.entity_id)
    assert updated is not None
    assert updated.entity_category is None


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


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2", "zappi1"])
async def test_green_energy_sensors_start_disabled(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
) -> None:
    """New installs do not get green energy: it is no proof of green energy."""
    registry = er.async_get(hass)
    green = [
        entry
        for entry in er.async_entries_for_config_entry(
            registry, init_integration.entry_id
        )
        if entry.unique_id.endswith("-energy_green")
    ]

    assert len(green) > 1
    assert {entry.disabled_by for entry in green} == {
        er.RegistryEntryDisabler.INTEGRATION
    }


@pytest.mark.parametrize("name", ["power", "energy today", "energy session"])
async def test_own_use_of_a_zappi_and_eddi_is_called_charge(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    name: str,
) -> None:
    """A Zappi and an Eddi use the same names for their own power and energy."""
    site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, site)

    names = {state.name for state in hass.states.async_all("sensor")}
    devices = ("Test Zappi 1", "Test Zappi 2", "Test Eddi 1", "Test Eddi 2")
    assert {f"{device} Charge {name}" for device in devices} <= names
    # A single clamp keeps the type that myenergi gives it
    assert "Test Zappi 1 CT1 internal load power" in names


async def _set_up_with_libbi_power(
    hass: HomeAssistant, entry: ConfigEntry, power: int | None
) -> None:
    """Set up a Libbi that charges with this many watts; negative discharges."""
    site = load_diagnostics("libbi1")
    libbi = find_device(site, "libbi", 10000041)
    libbi["ectt1"] = "Internal Load"
    if power is not None:
        libbi["ectp1"] = power
    await set_up(hass, entry, site)


async def test_own_power_of_a_libbi_is_called_battery_power(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """The power of a Libbi goes both ways: discharging is negative."""
    await _set_up_with_libbi_power(hass, mock_config_entry, -457)

    states = {state.name: state.state for state in hass.states.async_all("sensor")}
    assert states["Test Libbi 1 Battery power"] == "-457"


@pytest.mark.parametrize(
    ("power", "charge", "discharge"),
    [
        pytest.param(1200, "1200", "0", id="charging"),
        pytest.param(-457, "0", "457", id="discharging"),
        pytest.param(None, STATE_UNKNOWN, STATE_UNKNOWN, id="no-reading"),
    ],
)
async def test_libbi_charge_and_discharge_power(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    power: int | None,
    charge: str,
    discharge: str,
) -> None:
    """Charging and discharging each get a sensor that is never negative."""
    await _set_up_with_libbi_power(hass, mock_config_entry, power)

    states = {state.name: state.state for state in hass.states.async_all("sensor")}
    assert states["Test Libbi 1 Battery charge power"] == charge
    assert states["Test Libbi 1 Battery discharge power"] == discharge


@pytest.mark.parametrize(("size_wh", "usable"), [(20400, "18.4"), (10200, "9.2")])
async def test_libbi_usable_battery_capacity(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    size_wh: int,
    usable: str,
) -> None:
    """The capacity you can use, 4.6 kWh per module as in the myenergi datasheet.

    The Energy dashboard asks for this, not for the full battery size.
    """
    site = load_diagnostics("libbi1")
    find_device(site, "libbi", 10000041)["mbc"] = size_wh

    await set_up(hass, mock_config_entry, site)

    entity_id = get_entity_id(
        hass, "sensor", "77889900ab-10000041-usable_battery_capacity"
    )
    state = hass.states.get(entity_id)
    assert state.name == "Test Libbi 1 Usable battery capacity"
    assert state.state == usable
    assert state.attributes["unit_of_measurement"] == "kWh"


async def test_libbi_usable_battery_capacity_unknown_without_size(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """Without the battery size the usable capacity is unknown, not 0."""
    site = load_diagnostics("libbi1")
    del find_device(site, "libbi", 10000041)["mbc"]

    await set_up(hass, mock_config_entry, site)

    entity_id = get_entity_id(
        hass, "sensor", "77889900ab-10000041-usable_battery_capacity"
    )
    assert hass.states.get(entity_id).state == STATE_UNKNOWN
