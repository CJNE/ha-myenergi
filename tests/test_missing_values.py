"""Test sites where the cloud leaves a value out.

The cloud does not always send every field: a clamp (CT) that is not set up,
an Eddi with no temperature probe, a Zappi that has had no charge session.
The integration must still set up, create only the entities that make sense,
and log no warnings or errors.

These tests only cover what works today. Known problems with missing values
(#792 grid total) are fixed in their own threads, which add their tests
together with the fix.
"""

import copy
import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import load_diagnostics
from . import load_fixture_json


def unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the unique_id of every entity of the config entry."""
    return {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return errors from anywhere, and warnings from the integration or pymyenergi.

    Errors from Home Assistant itself count, because that is where an entity that
    raises while writing its state ends up.
    """
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.ERROR
        or (
            record.levelno >= logging.WARNING
            and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
        )
    ]


def device(data: list, kind: str, serial: int) -> dict:
    """Return one device of a recorded site, so a test can change it."""
    return next(
        item
        for group in data["devices"]
        for key, devices in group.items()
        if key == kind
        for item in devices
        if item["sno"] == serial
    )


async def set_up(hass, mock_config_entry, data) -> None:
    """Set up the integration with a changed copy of a recorded site."""
    with (
        patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=data),
        patch(
            "pymyenergi.zappi.Zappi.fetch_history_data",
            return_value=load_fixture_json("history_zappi"),
        ),
        patch(
            "pymyenergi.eddi.Eddi.fetch_history_data",
            return_value=load_fixture_json("history_eddi"),
        ),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED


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
    assert problems(caplog) == []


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
    assert problems(caplog) == []


async def test_eddi_without_temperature_probes(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """An Eddi that sends no probe temperatures gets no temperature sensors."""
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    probes = device(data, "eddi", 10000002)
    del probes["tp1"], probes["tp2"]

    await set_up(hass, mock_config_entry, data)

    ids = unique_ids(hass, mock_config_entry)
    assert "77889900ab-10000002-temp_1" not in ids
    assert "77889900ab-10000002-temp_2" not in ids
    assert "77889900ab-10000001-temp_1" in ids  # the other Eddi still has them
    assert problems(caplog) == []


async def test_zappi_without_charge_session(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
) -> None:
    """A Zappi that sends no session energy (`che`) still sets up without errors."""
    data = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    del device(data, "zappi", 10000321)["che"]

    await set_up(hass, mock_config_entry, data)

    assert problems(caplog) == []


async def _poll_changed_site(
    hass: HomeAssistant, entry: ConfigEntry, data: dict
) -> None:
    """Make the cloud send changed data, then run the next poll."""
    with (
        patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=data),
        patch(
            "pymyenergi.zappi.Zappi.fetch_history_data",
            return_value=load_fixture_json("history_zappi"),
        ),
        patch(
            "pymyenergi.eddi.Eddi.fetch_history_data",
            return_value=load_fixture_json("history_eddi"),
        ),
    ):
        await hass.data[DOMAIN][entry.entry_id].async_refresh()
        await hass.async_block_till_done()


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
    zappi = device(data, "zappi", serial)
    assert zappi["ectt4"] == before
    zappi["ectt4"] = after

    await _poll_changed_site(hass, init_integration, data)

    coordinator = hass.data[DOMAIN][init_integration.entry_id]
    polled = next(
        d for d in coordinator.client.get_devices_sync() if d.serial_number == serial
    )
    assert polled.ct4.name == after  # the changed data reached the integration
    assert init_integration.state is ConfigEntryState.LOADED
    assert coordinator.last_update_success
    assert problems(caplog) == []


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
    del device(data, "zappi", 10000021)["che"]
    await _poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN
    await _poll_changed_site(hass, init_integration, data)
    assert hass.states.get(entity_id).state == STATE_UNKNOWN

    await _poll_changed_site(
        hass, init_integration, load_diagnostics("eddi2_harvi2_zappi2")
    )
    assert hass.states.get(entity_id).state == value
    assert problems(caplog) == []
