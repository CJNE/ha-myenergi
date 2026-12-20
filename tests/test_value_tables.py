"""Value tables: which state one entity shows for each value the cloud sends.

Each test changes one field of one device in the recorded site
eddi2_harvi2_zappi2, runs a poll, and reads the entity's state. One row per
value, so a changed or new mapping shows up as one failing row.

These tables pin today's behaviour, including choices nobody has confirmed
against the myenergi app (a missing Zappi `sta` shows "Paused", a missing `pst`
shows an empty state). Values that make the poll log an error today (None, or a
code past the end of the list) are left out; they belong to a fix thread.
"""

import logging

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from . import REMOVED
from . import get_entity_id

ZAPPI = 10000021
EDDI = 10000001


@pytest.fixture
def site() -> str:
    """Use the site with two of each device for every test in this file."""
    return "eddi2_harvi2_zappi2"


async def state_after_change(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    set_device_field,
    domain: str,
    serial: int,
    key: str,
    field: str,
    value,
) -> str:
    """Send `value` in `field`, poll, and return the entity's state.

    Also checks that the poll logged no errors, and no warnings from the
    integration or pymyenergi. (Moving the clock makes asyncio warn that the
    test task was slow; that warning is not about the integration.)
    """
    entity_id = get_entity_id(hass, domain, f"77889900ab-{serial}-{key}")
    caplog.clear()
    await set_device_field(serial, field, value)
    assert [
        record
        for record in caplog.records
        if record.levelno >= logging.ERROR
        or (
            record.levelno >= logging.WARNING
            and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
        )
    ] == []
    return hass.states.get(entity_id).state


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
    """The Zappi Charge Mode select shows the mode for each `zmo` code.

    Code 0 ("None") is not one of the options, so Home Assistant shows unknown.
    """
    state = await state_after_change(
        hass, caplog, set_device_field, "select", ZAPPI, "charge_mode", "zmo", zmo
    )
    assert state == expected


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
    """The Eddi Operating Mode select shows Stopped only for status code 6."""
    state = await state_after_change(
        hass, caplog, set_device_field, "select", EDDI, "operating_mode", "sta", sta
    )
    assert state == expected
