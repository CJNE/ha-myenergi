"""Test the integration against API responses recorded from real installs.

The files in tests/fixtures/sites/ are real myenergi responses with serial
numbers replaced. tests/fixtures/sites/README.md says where each one comes from.
"""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import load_fixture_json
from . import setup_mock_myenergi_config_entry
from .const import MOCK_CONFIG

SITES = [
    "two_of_each",
    "eddi_zappi_harvi_three_phase",
    "zappi_harvi_single_phase",
    "zappi_ct6_missing",
    "zappi_fast_charging",
]


def _serials(site: str) -> set[int]:
    """Return the serial numbers of all devices in a site fixture."""
    serials = set()
    for group in load_fixture_json(f"sites/{site}")["devices"]:
        for kind in ("eddi", "zappi", "harvi", "libbi"):
            serials.update(device["sno"] for device in group.get(kind, []))
    return serials


@pytest.mark.parametrize("site", SITES)
async def test_site_sets_up_all_devices(hass: HomeAssistant, site: str) -> None:
    """Every recorded site loads and shows every device with available entities."""
    entry = await setup_mock_myenergi_config_entry(
        hass, {**MOCK_CONFIG, "client_data": f"sites/{site}"}
    )

    assert entry.state is ConfigEntryState.LOADED

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    identifiers = set().union(*(device.identifiers for device in devices))
    for serial in _serials(site):
        assert (DOMAIN, serial) in identifiers, f"No device for serial {serial}"

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert entities
    for entity in entities:
        if entity.disabled:
            continue
        state = hass.states.get(entity.entity_id)
        assert state is not None, f"{entity.entity_id} has no state"
        assert state.state != STATE_UNAVAILABLE, f"{entity.entity_id} is unavailable"


@pytest.mark.parametrize(
    ("unique_id", "expected"),
    [
        ("77889900ab-10000021-charge_mode", "Eco+"),
        ("77889900ab-10000321-charge_mode", "Fast"),
    ],
)
async def test_two_of_each_zappis_show_their_own_mode(
    hass: HomeAssistant, unique_id: str, expected: str
) -> None:
    """Two Zappis on one site each show their own charge mode."""
    await setup_mock_myenergi_config_entry(
        hass, {**MOCK_CONFIG, "client_data": "sites/two_of_each"}
    )

    state = hass.states.get(get_entity_id(hass, "select", unique_id))

    assert state.state == expected


@pytest.mark.parametrize(
    ("unique_id", "expected"),
    [
        ("77889900ab-10000002-temp_1", "48"),
        ("77889900ab-10000002-temp_2", "61"),
    ],
)
async def test_two_of_each_eddi_tank_temperatures(
    hass: HomeAssistant, unique_id: str, expected: str
) -> None:
    """The second Eddi shows its own tank temperatures."""
    await setup_mock_myenergi_config_entry(
        hass, {**MOCK_CONFIG, "client_data": "sites/two_of_each"}
    )

    state = hass.states.get(get_entity_id(hass, "sensor", unique_id))

    assert state.state == expected
