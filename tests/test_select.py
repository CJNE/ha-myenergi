"""Test myenergi selects: the value each one shows, and the command it sends.

Value tables change one field of one device in the recorded site
eddi2_harvi2_zappi2, run a poll, and read the select's state. One row per
value, so a changed or new mapping shows up as one failing row. Values that
make the poll log an error today (None, or a code past the end of the list)
are left out; they belong to a fix thread.

Command rows run once per device of that kind, so a command that reaches the
wrong device fails. To cover a new select option, add a row.
"""

from unittest.mock import patch

import pytest
from homeassistant.components.select import ATTR_OPTIONS
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_OPTION
from homeassistant.const import SERVICE_SELECT_OPTION
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from . import COMMAND_ERRORS
from . import REMOVED
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id
from . import snapshot_entities
from . import state_after_change
from .hub_api import HubApi

ENTRY = "77889900ab"
ZAPPI = 10000021
EDDI = 10000001
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]


@pytest.mark.parametrize(
    ("zmo", "expected"),
    [
        pytest.param(0, STATE_UNKNOWN, id="0"),
        pytest.param(1, "Fast", id="1"),
        pytest.param(2, "Eco", id="2"),
        pytest.param(3, "Eco+", id="3"),
        pytest.param(4, "Stopped", id="4"),
        pytest.param(REMOVED, STATE_UNKNOWN, id="missing"),
    ],
)
async def test_zappi_charge_mode(
    hass: HomeAssistant, caplog, set_device_field, zmo, expected: str
) -> None:
    """The Zappi Charging mode select shows the mode for each `zmo` code.

    Code 0 ("None") is not one of the options, so Home Assistant shows unknown.
    """
    state = await state_after_change(
        hass, caplog, set_device_field, "select", ZAPPI, "charge_mode", "zmo", zmo
    )
    assert state == expected


@pytest.mark.parametrize(
    ("sta", "expected"),
    [
        pytest.param(1, "Normal", id="1"),
        pytest.param(3, "Normal", id="3"),
        pytest.param(5, "Normal", id="5"),
        pytest.param(6, "Stopped", id="6"),
    ],
)
async def test_eddi_operating_mode(
    hass: HomeAssistant, caplog, set_device_field, sta, expected: str
) -> None:
    """The Eddi Operating mode select shows Stopped only for status code 6."""
    state = await state_after_change(
        hass, caplog, set_device_field, "select", EDDI, "operating_mode", "sta", sta
    )
    assert state == expected


@pytest.mark.parametrize("sta", [0, 2, 99, None, REMOVED])
async def test_eddi_operating_mode_is_unknown_for_an_unknown_status(
    hass: HomeAssistant, set_device_field, sta
) -> None:
    """A status without a name does not say the Eddi is in Normal mode."""
    await set_device_field(EDDI, "sta", sta)

    entity_id = get_entity_id(hass, "select", f"77889900ab-{EDDI}-operating_mode")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


SELECT_COMMANDS = [
    (
        ZAPPIS,
        "charge_mode",
        "Eco+",
        "pymyenergi.zappi.Zappi.set_charge_mode",
        ("Eco+",),
    ),
    (
        ZAPPIS,
        "charge_mode",
        "Fast",
        "pymyenergi.zappi.Zappi.set_charge_mode",
        ("Fast",),
    ),
    (
        ZAPPIS,
        "phase_setting_select",
        "1",
        "pymyenergi.zappi.Zappi.set_phase_setting",
        ("1",),
    ),
    (
        ZAPPIS,
        "phase_setting_select",
        "auto",
        "pymyenergi.zappi.Zappi.set_phase_setting",
        ("auto",),
    ),
    (
        EDDIS,
        "operating_mode",
        "Stopped",
        "pymyenergi.eddi.Eddi.set_operating_mode",
        ("Stopped",),
    ),
    (
        EDDIS,
        "operating_mode",
        "Normal",
        "pymyenergi.eddi.Eddi.set_operating_mode",
        ("Normal",),
    ),
]


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serial", "unique_id", "option", "target", "arguments"),
    [
        pytest.param(
            serial,
            unique_id,
            option,
            target,
            arguments,
            id=f"{serial}-{unique_id}-{option}",
        )
        for serials, unique_id, option, target, arguments in SELECT_COMMANDS
        for serial in serials
    ],
)
async def test_select_sends_command(
    hass: HomeAssistant,
    serial: int,
    unique_id: str,
    option: str,
    target: str,
    arguments: tuple,
) -> None:
    """Choosing an option on a select sends that option to that device only."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{unique_id}")
    await assert_command_reaches_device(
        hass,
        target,
        serial,
        arguments,
        lambda: hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
            blocking=True,
        ),
    )


@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("unique_id", "option"),
    [
        pytest.param(f"{ENTRY}-10000321-charge_mode", "Eco", id="zappi-charge-mode"),
        pytest.param(
            f"{ENTRY}-10000001-operating_mode", "Stopped", id="eddi-operating-mode"
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    unique_id: str,
    option: str,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        get_entity_id(hass, SELECT_DOMAIN, unique_id),
        {ATTR_OPTION: option},
        error,
        message,
        is_setting=True,
    )


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every select entity of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SELECT
    )


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every select entity of the Libbi site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.SELECT
    )


@pytest.mark.parametrize(
    ("serial", "key", "field", "value"),
    [
        pytest.param(ZAPPI, "charge_mode", "zmo", 9, id="zappi-zmo"),
        pytest.param(
            ZAPPI, "phase_setting_select", "phaseSetting", "TWO_PHASE", id="phases"
        ),
        pytest.param(EDDI, "operating_mode", "sta", 99, id="eddi-sta"),
    ],
)
async def test_unrecognised_value_shows_as_unknown(
    hass: HomeAssistant, set_device_field, serial: int, key: str, field: str, value
) -> None:
    """A value without a name never shows as one of the options."""
    await set_device_field(serial, field, value)

    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{key}")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.parametrize("site", ["libbi1"])
async def test_unrecognised_libbi_mode_shows_as_unknown(
    hass: HomeAssistant, set_device_field
) -> None:
    """The same for the Libbi."""
    await set_device_field(10000041, "lmo", "SOMETHING_NEW")

    entity_id = get_entity_id(hass, "select", f"{ENTRY}-10000041-operating_mode")
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


@pytest.mark.usefixtures("zappi_3", "init_integration")
async def test_zappi_3_offers_only_fast_and_eco_plus(hass: HomeAssistant) -> None:
    """A Zappi 3 has no Eco or Stopped mode, so the select does not offer them."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPI}-charge_mode")

    state = hass.states.get(entity_id)

    assert state.attributes[ATTR_OPTIONS] == ["Fast", "Eco+"]
    assert state.state == "Eco+"


@pytest.mark.usefixtures("zappi_3", "init_integration")
@pytest.mark.parametrize(
    ("key", "option"), [("charge_mode", "Fast"), ("phase_setting_select", "1")]
)
async def test_zappi_3_select_says_it_cannot_be_controlled(
    hass: HomeAssistant, key: str, option: str
) -> None:
    """A change the Zappi 3 would ignore is an error, not a silent success."""
    entity_id = get_entity_id(hass, "select", f"{ENTRY}-{ZAPPI}-{key}")

    with (
        patch("pymyenergi.connection.Connection.get") as sent,
        pytest.raises(ServiceValidationError) as raised,
    ):
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
            blocking=True,
        )

    assert str(raised.value) == "This device does not support this action"
    sent.assert_not_called()
