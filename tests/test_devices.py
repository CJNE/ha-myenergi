"""Each kind of device on its own, against the fake hub.

A site with one device, so nothing another device sends can hide a gap. The
replies come from diagnostics downloads: real ones of a Zappi, an Eddi and a
Harvi, and a hand-made Libbi (the Eddi is the second one of a site built from
several downloads, which has temperature probes). The changed and odd replies
were never captured.
"""

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi import DOMAIN

from . import entity_states
from . import get_entity_id
from . import load_diagnostics
from . import logged_problems
from . import next_poll
from .hub_api import HubApi

HUB = "hub-test_username"

# Per kind: the diagnostics file and the serial of the device to keep
DEVICES = {
    "zappi": ("zappi1", 10000321),
    "eddi": ("eddi2_harvi2_zappi2", 10000002),
    "harvi": ("harvi1_zappi1", 10000111),
    "libbi": ("libbi1", 10000041),
}

GRID = [
    "hub-power_grid",
    "hub-power_import",
    "hub-power_export",
    "hub-consumption_home",
    "hub-house_power",
]

# A field of the status and the entities that need it. "hub-" marks the hub's.
MISSING = {
    "zappi": {
        "dat": ["device_data_timestamp"],
        "sta": ["status"],
        "pst": ["overall_status", "plug_status", "plugged_in", "is_charging"],
        "zsh": ["status_detailed", "problem"],
        "zmo": ["charge_mode"],
        "lck": [
            "charge_when_locked",
            "locked",
            "lock_when_pluggedin",
            "lock_when_unplugged",
        ],
        "mgl": ["minimum_green_level"],
        "pri": ["device_priority"],
        "phaseSetting": ["num_phases", "phase_setting_select"],
        "che": ["charge_added"],
        "pwm": ["pwm"],
        "bsm": ["bsm"],
        "bst": ["bst"],
        "bss": ["bss"],
        "sbk": ["smart_boost_amount"],
        "sbh": ["smart_boost_ready_by"],
        "fwv": ["firmware_version"],
        "ectp4": ["ct4.power"],
        "vol": ["hub-voltage_grid"],
        "frq": ["hub-frequency_grid"],
        "gen": ["hub-power_generation"],
    },
    "eddi": {
        "dat": ["device_data_timestamp"],
        "sta": ["status", "operating_mode"],
        "che": ["consumed_session"],
        "hpri": ["heater_priority"],
        "hno": ["active_heater"],
        "r1a": ["r1a"],
        "r2a": ["r2a"],
        "pri": ["device_priority"],
        "fwv": ["firmware_version"],
        "vol": ["hub-voltage_grid"],
        "frq": ["hub-frequency_grid"],
        "grd": GRID,
    },
    "harvi": {
        "dat": ["device_data_timestamp"],
        "fwv": ["firmware_version"],
        # The only grid clamp
        "ectp1": ["ct1.power", "power-ct_grid", *GRID],
    },
    "libbi": {
        "dat": ["device_data_timestamp"],
        "sta": ["overall_status", "status"],
        "lmo": ["operating_mode"],
        "soc": ["state_of_charge"],
        "mbc": ["battery_size"],
        "mic": ["inverter_size"],
        "pri": ["device_priority"],
        "vol": ["supply_voltage", "hub-voltage_grid"],
        "frq": ["supply_frequency", "hub-frequency_grid"],
        "gen": ["hub-power_generation"],
        "grd": GRID,
    },
}

# A field, a new number for it and the states that then change
CHANGES = {
    "zappi": ("che", 7.5, {"charge_added": "7.5"}),
    "eddi": ("che", 1.5, {"consumed_session": "1.5"}),
    "harvi": (
        "ectp2",
        400,
        {
            "ct2.power": "400",
            "power-ct_generation_&_battery": "400",
            "hub-house_power": "388",
        },
    ),
    "libbi": ("soc", 70, {"state_of_charge": "70"}),
}


def _on_its_own(kind: str) -> dict:
    """Load a recorded site and leave only one device in it."""
    name, serial = DEVICES[kind]
    site = load_diagnostics(name)
    for group in site["devices"]:
        for key, devices in group.items():
            if isinstance(devices, list):
                group[key] = [d for d in devices if d["sno"] == serial]
    return site


def _key(kind: str, name: str) -> str:
    """Return the unique_id, without the entry id, of a name used in the tables."""
    if name.startswith("hub-"):
        return f"{HUB}-{name.removeprefix('hub-')}"
    return f"{DEVICES[kind][1]}-{name}"


def _device(site: dict, kind: str) -> dict:
    """Return the status of the one device of the site."""
    return next(group[kind][0] for group in site["devices"] if group.get(kind))


def _changed(before: dict, now: dict) -> dict[str, str]:
    """Return the states that differ, without the energy added up over time."""
    return {
        key: state
        for key, state in now.items()
        if state != before[key] and not key.endswith(("-energy_home", "-energy_house"))
    }


@pytest.fixture
def kind() -> str:
    """Return the kind of the device; tests parametrize it."""
    return "zappi"


@pytest.fixture
def site_data(kind: str) -> dict:
    """Make the fake hub send a site with only this device."""
    return _on_its_own(kind)


@pytest.fixture
def commands(mock_myenergi: HubApi) -> dict[str, Any]:
    """Let the fake hub accept commands. Change "status" to make it refuse."""
    hub = {"status": 0, "sent": []}
    answer = mock_myenergi.answer

    def accept(url: str) -> Any:
        prefixes = ("/cgi-zappi-", "/cgi-eddi-", "/cgi-libbi-", "/cgi-set-")
        if url.startswith((*prefixes, "/cgi-jlock-")):
            hub["sent"].append(url)
            return {"status": hub["status"], "cpm": 1}
        return answer(url)

    mock_myenergi.answer = accept
    return hub


@pytest.mark.parametrize("kind", list(DEVICES))
async def test_values(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    snapshot: SnapshotAssertion,
    init_integration: ConfigEntry,
) -> None:
    """What the entities of a lone device show."""
    # The older test package of the minimum version does not find these snapshots
    pytest.importorskip("pytest_homeassistant")
    states = entity_states(hass, init_integration)
    assert {
        key: state
        for key, state in states.items()
        if not key.endswith(("-energy_home", "-energy_house"))
    } == snapshot


@pytest.mark.parametrize(
    ("kind", "field", "names"),
    [
        pytest.param(kind, field, names, id=f"{kind}-{field}")
        for kind, fields in MISSING.items()
        for field, names in fields.items()
    ],
)
async def test_missing_field(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    kind: str,
    field: str,
    names: list[str],
) -> None:
    """A field that is not sent makes only its own entities unknown, never 0."""
    before = entity_states(hass, init_integration)

    value = _device(site_data, kind).pop(field)
    await next_poll(hass, freezer)

    now = entity_states(hass, init_integration)
    assert _changed(before, now) == {_key(kind, n): STATE_UNKNOWN for n in names}
    assert logged_problems(caplog) == []

    _device(site_data, kind)[field] = value
    await next_poll(hass, freezer)

    assert _changed(before, entity_states(hass, init_integration)) == {}


@pytest.mark.parametrize(
    ("kind", "field", "shown"),
    [
        # BRITTLE: the power of a device's own clamp is left out of charging, so
        # home power goes up by what the Eddi uses
        pytest.param(
            "eddi",
            "ectp1",
            {
                "ct1.power": STATE_UNKNOWN,
                "power-ct_internal_load": STATE_UNKNOWN,
                "hub-power_charging": STATE_UNKNOWN,
                "hub-consumption_home": "17070",
                "hub-house_power": "17070",
            },
            id="eddi-own-power",
        ),
        # BRITTLE: unknown generation counts as none in home power
        pytest.param(
            "eddi",
            "gen",
            {
                "hub-power_generation": STATE_UNKNOWN,
                "hub-consumption_home": "14059",
                "hub-house_power": "14059",
            },
            id="eddi-generation",
        ),
        # BRITTLE: the same for a generation clamp on a Harvi
        pytest.param(
            "harvi",
            "ectp2",
            {
                "ct2.power": STATE_UNKNOWN,
                "power-ct_generation_&_battery": STATE_UNKNOWN,
                "hub-house_power": "-12",
            },
            id="harvi-generation-clamp",
        ),
    ],
)
async def test_totals_with_a_missing_part(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    kind: str,
    field: str,
    shown: dict[str, str],
) -> None:
    """A total counts a part that is not sent as 0, so it can be wrong."""
    before = entity_states(hass, init_integration)

    del _device(site_data, kind)[field]
    await next_poll(hass, freezer)

    changed = _changed(before, entity_states(hass, init_integration))
    assert changed == {_key(kind, name): state for name, state in shown.items()}


async def test_missing_grid_power_is_added_up_from_the_clamps(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
) -> None:
    """BRITTLE: without grd, grid power silently becomes the sum of the grid clamps."""
    zappi = _device(site_data, "zappi")
    del zappi["grd"]
    zappi.update(ectp4=100, ectp5=200, ectp6=300)
    await next_poll(hass, freezer)

    states = entity_states(hass, init_integration)
    assert states[f"{HUB}-power_grid"] == "600"
    assert states[f"{HUB}-consumption_home"] == "600"


@pytest.mark.parametrize("value", [None, 127], ids=["left-out", "no-probe-code"])
@pytest.mark.parametrize("kind", ["eddi"])
async def test_unplugged_temperature_probe_shows_minus_one(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    value: int | None,
) -> None:
    """GAP: a probe that stops sending during a run shows -1 °C, not unknown."""
    eddi = _device(site_data, "eddi")
    if value is None:
        del eddi["tp1"]
    else:
        eddi["tp1"] = value
    await next_poll(hass, freezer)

    states = entity_states(hass, init_integration)
    assert states[_key("eddi", "temp_1")] == "-1"


@pytest.mark.parametrize(
    ("kind", "field"),
    [
        ("zappi", "sta"),
        ("zappi", "zmo"),
        ("zappi", "che"),
        ("zappi", "vol"),
        ("eddi", "sta"),
        ("eddi", "grd"),
        ("harvi", "ectp1"),
        ("libbi", "soc"),
    ],
)
async def test_field_of_the_wrong_type(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    kind: str,
    field: str,
) -> None:
    """Text where a number belongs gives unknown and one warning, not one per poll."""
    before = entity_states(hass, init_integration)

    _device(site_data, kind)[field] = "abc"
    for _ in range(3):
        await next_poll(hass, freezer)

    changed = _changed(before, entity_states(hass, init_integration))
    assert set(changed.values()) == {STATE_UNKNOWN}
    [warning] = logged_problems(caplog)
    assert f"{field}='abc'" in warning.getMessage()


@pytest.mark.parametrize("kind", list(DEVICES))
async def test_new_fields_and_device_kinds_are_ignored(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    kind: str,
) -> None:
    """Fields, a device kind and an order never sent before change nothing."""
    before = entity_states(hass, init_integration)
    field, number, shown = CHANGES[kind]

    # One real change, to see that the new reply was read
    _device(site_data, kind).update({field: number, "newField": {"nested": [1]}})
    site_data["devices"] = [
        {"newdevice": [{"sno": 1}]},
        *reversed(site_data["devices"]),
    ]
    await next_poll(hass, freezer)

    changed = _changed(before, entity_states(hass, init_integration))
    assert changed == {_key(kind, name): state for name, state in shown.items()}
    assert logged_problems(caplog) == []


@pytest.mark.parametrize("kind", list(DEVICES))
async def test_numbers_sent_as_text(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    kind: str,
) -> None:
    """A number the API starts to send as text is read the same."""
    before = entity_states(hass, init_integration)
    field, number, shown = CHANGES[kind]

    _device(site_data, kind)[field] = str(number)
    await next_poll(hass, freezer)

    changed = _changed(before, entity_states(hass, init_integration))
    assert changed == {_key(kind, name): state for name, state in shown.items()}


@pytest.mark.parametrize(
    ("kind", "name", "expected"),
    [
        ("zappi", "status", "Boosting"),
        ("eddi", "status", "Boosting"),
        ("harvi", "hub-power_grid", "-12"),
        ("libbi", "state_of_charge", "65"),
    ],
)
async def test_setup_with_nothing_but_the_serial(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    mock_config_entry: ConfigEntry,
    site_data: dict,
    kind: str,
    name: str,
    expected: str,
) -> None:
    """A device that sends only its serial sets up; values show up when they come."""
    full = site_data["devices"]
    site_data["devices"] = [{kind: [{"sno": DEVICES[kind][1]}]}]

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    states = entity_states(hass, mock_config_entry)
    assert states[_key(kind, name)] == STATE_UNKNOWN
    assert logged_problems(caplog) == []

    site_data["devices"] = full
    await next_poll(hass, freezer)

    assert entity_states(hass, mock_config_entry)[_key(kind, name)] == expected


@pytest.mark.parametrize(
    ("time", "expected"),
    [
        pytest.param("17:05:36", "2026-12-13T17:05:36+00:00", id="stale"),
        pytest.param("17:00:00", "2026-12-13T17:00:00+00:00", id="older-than-before"),
    ],
)
async def test_old_reply_is_shown_as_current(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
    time: str,
    expected: str,
) -> None:
    """BRITTLE: a reply with an old time, even an older one, is taken as current.

    Only "Last seen" shows the age. Nothing is marked unavailable or refused.
    """
    _device(site_data, "zappi").update(tim=time, grd=999)
    freezer.tick(3600)
    await next_poll(hass, freezer)

    states = entity_states(hass, init_integration)
    assert states[_key("zappi", "device_data_timestamp")] == expected
    assert states[f"{HUB}-power_grid"] == "999"


# The service, the select it is called on, its data and the request it makes
COMMANDS = [
    pytest.param(
        "zappi", "select_option", "charge_mode", {"option": "Eco"},
        "/cgi-zappi-mode-Z10000321-2-0-0-0000", id="zappi-mode",
    ),
    pytest.param(
        "zappi", "myenergi_stop_boost", "charge_mode", {},
        "/cgi-zappi-mode-Z10000321-0-2-0-0000", id="zappi-stop-boost",
    ),
    pytest.param(
        "zappi", "myenergi_unlock", "charge_mode", {},
        "/cgi-jlock-10000321-00000010", id="zappi-unlock",
    ),
    pytest.param(
        "zappi", "set_value", "minimum_green_level", {"value": 60},
        "/cgi-set-min-green-Z10000321-60", id="zappi-min-green",
    ),
    pytest.param(
        "zappi", "set_value", "device_priority", {"value": 1},
        "/cgi-set-priority-Z10000321-1", id="zappi-priority",
    ),
    pytest.param(
        "eddi", "select_option", "operating_mode", {"option": "Stopped"},
        "/cgi-eddi-mode-E10000002-0", id="eddi-mode",
    ),
    pytest.param(
        "eddi", "myenergi_eddi_boost", "operating_mode",
        {"target": "Heater 2", "time": 20},
        "/cgi-eddi-boost-E10000002-10-2-20", id="eddi-boost",
    ),
    pytest.param(
        "eddi", "set_value", "device_priority", {"value": 1},
        "/cgi-set-priority-E10000002-1", id="eddi-priority",
    ),
    pytest.param(
        "libbi", "select_option", "operating_mode", {"option": "Stopped"},
        "/cgi-libbi-mode-L10000041-0", id="libbi-mode",
    ),
    pytest.param(
        "libbi", "set_value", "device_priority", {"value": 2},
        "/cgi-set-priority-L10000041-2", id="libbi-priority",
    ),
]  # fmt: skip


async def _call(
    hass: HomeAssistant,
    entry: ConfigEntry,
    kind: str,
    service: str,
    name: str,
    data: dict,
) -> None:
    """Call a service on one entity of the device, as an automation does."""
    platform = NUMBER_DOMAIN if service == "set_value" else SELECT_DOMAIN
    domain = DOMAIN if service.startswith("myenergi_") else platform
    entity_id = get_entity_id(
        hass, platform, f"{entry.entry_id}-{DEVICES[kind][1]}-{name}"
    )
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


@pytest.mark.parametrize(("kind", "service", "name", "data", "request_sent"), COMMANDS)
async def test_command(
    hass: HomeAssistant,
    commands: dict,
    init_integration: ConfigEntry,
    kind: str,
    service: str,
    name: str,
    data: dict,
    request_sent: str,
) -> None:
    """An action sends this request to the hub, once."""
    await _call(hass, init_integration, kind, service, name, data)

    assert commands["sent"] == [request_sent]


@pytest.mark.parametrize(("kind", "service", "name", "data", "request_sent"), COMMANDS)
async def test_refused_command(
    hass: HomeAssistant,
    commands: dict,
    init_integration: ConfigEntry,
    kind: str,
    service: str,
    name: str,
    data: dict,
    request_sent: str,
) -> None:
    """A command the hub refuses raises an error and changes no state."""
    commands["status"] = -12
    before = entity_states(hass, init_integration)

    with pytest.raises(HomeAssistantError, match="refused"):
        await _call(hass, init_integration, kind, service, name, data)

    assert commands["sent"] == [request_sent]
    assert entity_states(hass, init_integration) == before


@pytest.mark.parametrize("kind", ["libbi"])
async def test_libbi_charge_target_needs_the_app_login(
    hass: HomeAssistant, commands: dict, init_integration: ConfigEntry
) -> None:
    """Without the app login the action says so and sends nothing."""
    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            init_integration,
            "libbi",
            "myenergi_libbi_charge_target",
            "operating_mode",
            {"chargetarget": 5100},
        )

    assert commands["sent"] == []
