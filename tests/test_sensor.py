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
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from unittest.mock import PropertyMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import EntityCategory
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pymyenergi.exceptions import MyenergiException
from pymyenergi.zappi import ZSH_STATUS
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import DOMAIN
from custom_components.myenergi.coordinator import TARIFF_SCAN_INTERVAL

from . import REMOVED
from . import async_fire_time_changed
from . import create_mock_myenergi_config_entry
from . import find_device
from . import get_entity_id
from . import load_diagnostics
from . import logged_problems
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
from .const import MOCK_APP_CONFIG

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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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


@pytest.mark.parametrize(
    "unique_id",
    [
        f"{HUB}-firmware_version",
        f"{HUB}-serial_number",
        f"{ZAPPI_SERIAL}-firmware_version",
        f"{ZAPPI_SERIAL}-serial_number",
    ],
)
async def test_firmware_and_serial_number_are_diagnostic(
    hass: HomeAssistant, init_integration: ConfigEntry, unique_id: str
) -> None:
    """Firmware and serial number of hubs and devices are diagnostic entities."""
    entity_id = get_entity_id(hass, "sensor", unique_id)
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.entity_category is EntityCategory.DIAGNOSTIC


async def test_number_of_phases_is_a_normal_sensor_without_device_class(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
) -> None:
    """Number of phases has no entity category and no device class.

    The category was once passed as the device class.
    """
    await set_up(hass, mock_config_entry, load_diagnostics("eddi2_harvi2_zappi2"))

    entity_id = get_entity_id(hass, "sensor", f"{ZAPPI_SERIAL}-num_phases")
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.entity_category is None
    assert entry.original_device_class is None


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_inverter_size_is_a_power(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The inverter size is a power rating, so it is in kW, not kWh."""
    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000041-inverter_size")

    assert hass.states.get(entity_id).attributes["unit_of_measurement"] == "kW"


@pytest.mark.parametrize(
    ("site", "key"),
    [
        ("eddi2_harvi2_zappi2", "hub-test_username-frequency_grid"),
        ("libbi1", "10000041-supply_frequency"),
    ],
)
async def test_frequency_sensors_have_a_device_class(
    hass: HomeAssistant, init_integration: ConfigEntry, key: str
) -> None:
    """Both frequency sensors are a frequency, still shown with two decimals.

    With the device class alone Home Assistant would round 49.98 Hz to 50 Hz.
    """
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{key}")

    assert hass.states.get(entity_id).attributes["device_class"] == "frequency"
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.options["sensor"]["suggested_display_precision"] == 2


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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
) -> None:
    """A clamp that measures a battery gives the hub a battery power sensor."""
    await _set_up_with_zappi_clamp_1(hass, mock_config_entry, "AC Battery")

    entity_id = get_entity_id(hass, "sensor", f"{HUB}-power_battery")
    assert hass.states.get(entity_id).state == "1500"


async def test_no_hub_battery_power_without_a_battery_clamp(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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


@pytest.mark.parametrize("key", ["status", "status_detailed"])
async def test_zappi_status_sensors_are_diagnostic(
    hass: HomeAssistant, init_integration: ConfigEntry, key: str
) -> None:
    """Both status sensors are listed under the Zappi's diagnostics."""
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-{key}")
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.entity_category is EntityCategory.DIAGNOSTIC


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


@pytest.mark.usefixtures("init_integration")
async def test_zappi_status_detailed_lists_its_states(hass: HomeAssistant) -> None:
    """The listed states are the app's names for `zsh`."""
    options = _state_options(hass, ZAPPI, "status_detailed")

    assert set(options) == set(ZSH_STATUS.values())
    assert len(options) == len(set(options))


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


@pytest.mark.parametrize("key", ["smart_boost_amount", "boost_amount"])
async def test_zappi_boost_amounts_have_no_state_class(
    hass: HomeAssistant, init_integration: ConfigEntry, key: str
) -> None:
    """The boost amounts are a setting, not a meter, so they get no state class.

    Home Assistant warns about an energy sensor with state class "measurement".
    """
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-{key}")
    state = hass.states.get(entity_id)
    assert state.attributes["device_class"] == "energy"
    assert "state_class" not in state.attributes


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


def _state_options(hass: HomeAssistant, serial: int, key: str) -> list[str]:
    """Return the states a sensor says it can have."""
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{serial}-{key}")
    state = hass.states.get(entity_id)
    assert state.attributes["device_class"] == "enum"
    return state.attributes["options"]


async def test_status_sensors_list_their_states(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The states are listed, so automations can offer them."""
    assert _state_options(hass, ZAPPI, "status") == [
        "Paused",
        "Charging",
        "Boosting",
        "Completed",
    ]
    assert _state_options(hass, ZAPPI, "plug_status") == [
        "EV Disconnected",
        "EV Connected",
        "Waiting for EV",
        "EV ready to charge",
        "Charging",
        "Fault",
    ]
    assert _state_options(hass, EDDI, "status") == [
        "Paused",
        "Diverting",
        "Boosting",
        "Max temp reached",
        "Stopped",
    ]


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_status_lists_each_state_once(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Several Libbi codes share a text; the list has it once."""
    options = _state_options(hass, 10000041, "status")
    assert "Discharging" in options
    assert len(options) == len(set(options))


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


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """Every sensor entity of the recorded site has the expected details and state."""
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


@pytest.mark.usefixtures("libbi_charge_target")
@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """Every sensor entity of the Libbi site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SENSOR
    )


@pytest.mark.usefixtures("libbi_charge_target", "init_integration")
@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_charge_target_has_no_state_class(hass: HomeAssistant) -> None:
    """The Libbi charge target is a setting, not a measurement or a counter.

    Home Assistant warns when an energy sensor has state class "measurement",
    and the target is neither a total nor a total that only increases, so it
    has no state class.
    """
    entity_id = get_entity_id(hass, "sensor", "77889900ab-10000041-charge_target")
    state = hass.states.get(entity_id)
    assert state.state == "12.88"
    assert "state_class" not in state.attributes


ALL_DAYS_AT_36_PENCE = [
    {
        "days": [1, 2, 3, 4, 5, 6, 7],
        "energySetupId": "es-1",
        "tariffs": [{"fromMinutes": 0, "toMinutes": 1440, "price": 36}],
    }
]


@pytest.mark.parametrize(
    ("currency", "options", "state", "unit"),
    [
        pytest.param("GBP", {}, "36", "p/kWh", id="pounds-default"),
        pytest.param(
            "GBP", {"price_unit": "main"}, "0.36", "GBP/kWh", id="pounds-main"
        ),
        pytest.param("EUR", {}, "36", "ct/kWh", id="euro-default"),
        pytest.param("EUR", {"price_unit": "main"}, "0.36", "EUR/kWh", id="euro-main"),
    ],
)
async def test_import_price_unit(
    hass: HomeAssistant,
    mock_myenergi: None,
    account_api: AccountApi,
    currency: str,
    options: dict,
    state: str,
    unit: str,
) -> None:
    """Import Price is in the currency set in Home Assistant.

    The default is the small unit the myenergi app shows (pence or cents). The
    "main" option gives the currency per kWh the Energy dashboard needs.
    """
    hass.config.currency = currency
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(
        hass, data=MOCK_APP_CONFIG, options=options
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = tariff_state(hass, "import_price")
    assert price.state == state
    assert price.attributes["unit_of_measurement"] == unit


def _half_hour_prices(day: date, first: float) -> list[dict]:
    """48 prices for a day: the first half hour costs `first`, each next one 0.001 more."""
    midnight = datetime.combine(day, time())
    return [
        {
            "validFrom": (midnight + timedelta(minutes=30 * slot)).isoformat(),
            "validTo": (midnight + timedelta(minutes=30 * slot + 30)).isoformat(),
            "valueWithVAT": round(first + slot / 1000, 3),
            "valueWithoutVAT": round(first + slot / 1000, 3),
        }
        for slot in range(48)
    ]


async def test_import_price_of_a_dynamic_tariff(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """Without a saved schedule, Import price is myenergi's price of this half hour.

    It is passed on unchanged and follows the half hours, also past midnight.
    """
    today = date(2026, 12, 23)
    tomorrow = today + timedelta(days=1)
    account_api.prices = {
        today.isoformat(): _half_hour_prices(today, 14.001),
        tomorrow.isoformat(): _half_hour_prices(tomorrow, 2.793),
    }
    freezer.move_to(datetime.combine(today, time(23, 10), dt_util.DEFAULT_TIME_ZONE))

    await set_up_with_app_login(hass)

    price = tariff_state(hass, "import_price")
    assert price.state == "14.047"
    assert price.attributes["band_start"] == "23:00"
    assert price.attributes["band_end"] == "23:30"

    for moment, expected in (
        (datetime.combine(today, time(23, 30, 5)), "14.048"),
        (datetime.combine(tomorrow, time(0, 0, 5)), "2.793"),
    ):
        freezer.move_to(moment.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert tariff_state(hass, "import_price").state == expected


async def test_import_price_unknown_when_the_price_read_fails(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """A failing price read leaves the supplier and tariff available."""
    account_api.price_error = MyenergiException(500)

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "unknown"
    assert tariff_state(hass, "energy_tariff").state == "Standard Variable"


async def test_saved_schedule_needs_no_price_read(
    hass: HomeAssistant, mock_myenergi: None, account_api: AccountApi
) -> None:
    """With a saved schedule the half-hour prices are not asked for."""
    account_api.schedules = ALL_DAYS_AT_36_PENCE

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "36"
    paths = [path for _, path in account_api.requests]
    assert not [path for path in paths if path.endswith("GetBestPriceIntervalsGraph")]


async def test_import_price_when_only_tomorrows_read_fails(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """A failing read of tomorrow's prices keeps today's."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): _half_hour_prices(today, 14.001)}
    account_api.price_error = MyenergiException(500)
    account_api.price_error_day = "2026-12-24"
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))

    await set_up_with_app_login(hass)

    assert tariff_state(hass, "import_price").state == "14.025"


async def test_import_price_when_tomorrow_is_not_published_at_midnight(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """Without prices for tomorrow, today's are shown, and the new day's are asked for.

    After midnight the price is read at the half-hour change, without waiting
    for the hourly refresh.
    """
    today = date(2026, 12, 23)
    tomorrow = today + timedelta(days=1)
    account_api.prices = {today.isoformat(): _half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(23, 40), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)
    assert tariff_state(hass, "import_price").state == "14.048"

    account_api.prices[tomorrow.isoformat()] = _half_hour_prices(tomorrow, 2.793)
    freezer.move_to(
        datetime.combine(tomorrow, time(0, 0, 5), dt_util.DEFAULT_TIME_ZONE)
    )
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert tariff_state(hass, "import_price").state == "2.793"


async def test_import_price_keeps_known_prices_when_a_later_read_fails(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """Prices read before are used when the hourly price read fails."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): _half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.price_error = MyenergiException(500)
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "import_price").state == "14.027"


async def test_import_price_keeps_known_prices_when_a_later_reply_is_empty(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """An empty reply for a day does not remove prices already read."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): _half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.prices = {}
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "import_price").state == "14.027"


@pytest.mark.parametrize("error", [None, MyenergiException(500)])
async def test_import_price_drops_known_prices_when_the_tariff_changes(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: None,
    account_api: AccountApi,
    error: Exception | None,
) -> None:
    """Prices of the previous tariff are not shown for the new one."""
    today = date(2026, 12, 23)
    account_api.prices = {today.isoformat(): _half_hour_prices(today, 14.001)}
    freezer.move_to(datetime.combine(today, time(12, 10), dt_util.DEFAULT_TIME_ZONE))
    await set_up_with_app_login(hass)

    account_api.current_provider = OCTOPUS_GO
    account_api.prices = {}
    account_api.price_error = error
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert tariff_state(hass, "energy_tariff").state == "Intelligent Octopus Go"
    assert tariff_state(hass, "import_price").state == "unknown"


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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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
        assert state.name == f"Test Eddi 1 clamps CT{clamp} grid power"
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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None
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
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None, site: str
) -> None:
    """A new install gets no second grid or solar sensor on a device."""
    await set_up(hass, mock_config_entry, load_diagnostics(site))

    ids = unique_ids(hass, mock_config_entry)
    assert "77889900ab-hub-test_username-power_grid" in ids
    assert "77889900ab-hub-test_username-energy_imported" in ids
    assert ids.isdisjoint(f"77889900ab-{key}" for key in HOUSE_SENSORS[site])


@pytest.mark.parametrize("site", HOUSE_SENSORS)
async def test_existing_house_sensors_on_a_device_stay(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: None, site: str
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


async def test_harvi_keeps_its_totals(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Measuring is all a Harvi does, so its solar total stays on the Harvi."""
    ids = unique_ids(hass, init_integration)
    assert "77889900ab-10000111-power-ct_generation" in ids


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


@pytest.mark.usefixtures("init_integration")
async def test_zappi_status_names(hass: HomeAssistant) -> None:
    """The combined sensor is "Status"; the `sta` sensor is "Charger status"."""
    registry = er.async_get(hass)
    for key, name, category in (
        ("overall_status", "Status", None),
        ("status", "Charger status", EntityCategory.DIAGNOSTIC),
    ):
        entry = registry.async_get(
            get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-{key}")
        )
        assert (entry.original_name, entry.entity_category) == (name, category)

    assert _state_options(hass, ZAPPI, "overall_status") == [
        "Disconnected",
        "Paused",
        "Charging",
        "Completed",
        "Fault",
    ]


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


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_status_names(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The summary is "Status"; the full list is the diagnostic "Status detailed"."""
    registry = er.async_get(hass)
    for key, name, category in (
        ("overall_status", "Status", None),
        ("status", "Status detailed", EntityCategory.DIAGNOSTIC),
    ):
        entry = registry.async_get(
            get_entity_id(hass, "sensor", f"77889900ab-10000041-{key}")
        )
        assert (entry.original_name, entry.entity_category) == (name, category)


@pytest.mark.usefixtures("init_integration")
async def test_zappi_plug_sensor_is_called_ev_status(hass: HomeAssistant) -> None:
    """The plug sensor is "EV status"; its unique ID stays."""
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-plug_status")
    assert er.async_get(hass).async_get(entity_id).original_name == "EV status"
