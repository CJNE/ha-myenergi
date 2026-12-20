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

The "Last update" sensor (#805) shows the date (`dat`) and time (`tim`) the
cloud sends with each device's status. When a device stops reporting, the
cloud keeps sending the last status, so the timestamp stops moving. Users
alert on that.
"""

import copy

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from custom_components.myenergi import DOMAIN

from . import REMOVED
from . import find_device
from . import get_entity_id
from . import load_diagnostics
from . import logged_errors
from . import poll_changed_site
from . import set_up
from . import state_after_change
from . import unique_ids

SITE = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
ZAPPI = 10000021
EDDI = 10000001


TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_grid",
)
TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_export",
)
TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID = (
    "sensor",
    "77889900ab-hub-test_username-power_import",
)
TEST_EDDI_SENSOR_TEMP_1_ENTITY_ID = ("sensor", "77889900ab-10088800-temp_1")
TEST_EDDI_SENSOR_TEMP_2_ENTITY_ID = ("sensor", "77889900ab-10088800-temp_2")


@pytest.mark.usefixtures("init_integration")
async def test_sensor(hass: HomeAssistant) -> None:
    """The hub grid power sensor shows the grid reading."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "4429"


@pytest.mark.usefixtures("init_integration")
async def test_sensor_power_import(hass: HomeAssistant) -> None:
    """While importing, grid import equals grid power and export is 0."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    entity_state_import = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID)
    )
    entity_state_export = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID)
    )
    assert entity_state
    assert entity_state_import
    assert entity_state_export
    assert entity_state.state == "4429"
    assert entity_state_import.state == "4429"
    assert entity_state_export.state == "0"


@pytest.mark.parametrize("site", ["client_exporting"])
@pytest.mark.usefixtures("init_integration")
async def test_sensor_power_export(hass: HomeAssistant) -> None:
    """While exporting, export is the positive grid power and import is 0."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_GRID_ENTITY_ID)
    )
    entity_state_import = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_IMPORT_ENTITY_ID)
    )
    entity_state_export = hass.states.get(
        get_entity_id(hass, *TEST_HUB_SENSOR_POWER_EXPORT_ENTITY_ID)
    )
    assert entity_state
    assert entity_state_import
    assert entity_state_export
    assert entity_state.state == "-1234"
    assert entity_state_import.state == "0"
    assert entity_state_export.state == "1234"


@pytest.mark.usefixtures("init_integration")
async def test_eddi_temp_sensor(hass: HomeAssistant) -> None:
    """The Eddi shows tank 1 temperature from tp1."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_SENSOR_TEMP_1_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "49"


@pytest.mark.usefixtures("init_integration")
async def test_eddi_temp_sensor_2(hass: HomeAssistant) -> None:
    """The Eddi shows tank 2 temperature from tp2."""

    entity_state = hass.states.get(
        get_entity_id(hass, *TEST_EDDI_SENSOR_TEMP_2_ENTITY_ID)
    )
    assert entity_state
    assert entity_state.state == "54"


@SITE
@pytest.mark.parametrize(
    ("sta", "expected"),
    [
        pytest.param(0, "Unkn0", id="0"),
        pytest.param(1, "Paused", id="1"),
        pytest.param(2, "Unkn2", id="2"),
        pytest.param(3, "Charging", id="3"),
        pytest.param(4, "Boosting", id="4"),
        pytest.param(5, "Completed", id="5"),
        pytest.param(REMOVED, "Paused", id="missing"),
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


@SITE
@pytest.mark.parametrize(
    ("pst", "expected"),
    [
        pytest.param("A", "EV Disconnected", id="A"),
        pytest.param("B1", "EV Connected", id="B1"),
        pytest.param("B2", "Waiting for EV", id="B2"),
        pytest.param("C1", "EV ready to charge", id="C1"),
        pytest.param("C2", "Charging", id="C2"),
        pytest.param("F", "Fault", id="F"),
        pytest.param("U", "", id="U"),
        pytest.param("X", "", id="unknown-code"),
        pytest.param(None, "", id="None"),
        pytest.param(REMOVED, "", id="missing"),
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


@SITE
@pytest.mark.parametrize(
    ("sta", "expected"),
    [
        pytest.param(0, "Unkn0", id="0"),
        pytest.param(1, "Paused", id="1"),
        pytest.param(2, "Unkn2", id="2"),
        pytest.param(3, "Diverting", id="3"),
        pytest.param(4, "Boosting", id="4"),
        pytest.param(5, "Max temp reached", id="5"),
        pytest.param(6, "Stopped", id="6"),
        pytest.param(REMOVED, "Paused", id="missing"),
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
    assert logged_errors(caplog) == []


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
async def test_zappi_with_unused_ct4_to_ct6(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """Clamps 4 to 6 set to "None" get no sensors, and nothing is logged.

    In two_of_each Zappi 2 has no clamps on 4 to 6 and Zappi 1 has three.
    """
    ids = unique_ids(hass, init_integration)
    for clamp in (4, 5, 6):
        assert f"77889900ab-10000021-ct{clamp}.power" in ids
        assert f"77889900ab-10000321-ct{clamp}.power" not in ids
    assert logged_errors(caplog) == []


async def test_eddi_without_temperature_probes(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """An Eddi that sends no probe temperatures gets no temperature sensors."""
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    probes = find_device(data, "eddi", 10000002)
    del probes["tp1"], probes["tp2"]

    await set_up(hass, mock_config_entry, data)

    ids = unique_ids(hass, mock_config_entry)
    assert "77889900ab-10000002-temp_1" not in ids
    assert "77889900ab-10000002-temp_2" not in ids
    assert "77889900ab-10000001-temp_1" in ids  # the other Eddi still has them
    assert logged_errors(caplog) == []


async def test_zappi_without_charge_session(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """A Zappi that sends no session energy (`che`) still sets up without errors."""
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    del find_device(data, "zappi", 10000321)["che"]

    await set_up(hass, mock_config_entry, data)

    assert logged_errors(caplog) == []


@pytest.mark.parametrize(
    ("serial", "before", "after"),
    [
        (10000021, "Grid", "None"),  # a clamp is taken out of use
        (10000321, "None", "Grid"),  # a clamp is put to use
    ],
)
@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
async def test_clamp_role_changes_while_running(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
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

    await poll_changed_site(hass, init_integration, data)

    coordinator = hass.data[DOMAIN][init_integration.entry_id]
    polled = next(
        d for d in coordinator.client.get_devices_sync() if d.serial_number == serial
    )
    assert polled.ct4.name == after  # the changed data reached the integration
    assert init_integration.state is ConfigEntryState.LOADED
    assert coordinator.last_update_success
    assert logged_errors(caplog) == []


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
async def test_sensor_comes_back_after_missing_value(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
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
    await poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN
    await poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    await poll_changed_site(
        hass, init_integration, load_diagnostics("eddi2_harvi2_zappi2")
    )
    assert hass.states.get(entity_id).state == value
    assert logged_errors(caplog) == []


@SITE
async def test_timestamp_follows_device_status(
    hass: HomeAssistant, init_integration: ConfigEntry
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
    await poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).last_changed == first.last_changed

    find_device(data, "zappi", ZAPPI)["tim"] = "13:37:15"
    await poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == "2025-01-17T13:37:15+00:00"

    del find_device(data, "zappi", ZAPPI)["tim"]
    await poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN
