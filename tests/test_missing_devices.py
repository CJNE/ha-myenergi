"""Test sites where a device, or a whole type of device, is not in the reply.

Sites differ: some have only a Zappi, some only a Harvi, and the cloud can
leave a device out of a single reply. The integration must set up with what is
there, create entities only for those devices, and log no warnings or errors.

These tests only cover what works today. Whether entities should show their
last values or become unavailable while a device is missing is a product
decision for a separate thread, so the states are not checked.
"""

import copy

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import load_diagnostics
from .test_missing_values import _poll_changed_site
from .test_missing_values import problems
from .test_missing_values import set_up

ALL_DEVICES = {
    "eddi": {"10000001", "10000002"},
    "harvi": {"10000011", "10000111"},
    "zappi": {"10000021", "10000321"},
}


def without(data: dict, *kinds: str) -> dict:
    """Return a copy of a recorded site with all devices of some kinds removed."""
    data = copy.deepcopy(data)
    for group in data["devices"]:
        for kind in kinds:
            if kind in group:
                group[kind] = []
    return data


def serials_with_entities(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the part of every unique_id that names a device (or the hub)."""
    return {
        entity.unique_id.split("-")[1]
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


@pytest.mark.parametrize(
    "kept",
    [
        pytest.param(("zappi",), id="only-zappi"),
        pytest.param(("eddi",), id="only-eddi"),
        pytest.param(("harvi",), id="only-harvi"),
        pytest.param((), id="hub-only"),
    ],
)
async def test_site_with_only_some_device_types(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    kept: tuple[str, ...],
) -> None:
    """A site that has only some device types gets entities for those only."""
    data = without(
        load_diagnostics("eddi2_harvi2_zappi2"),
        *(kind for kind in ALL_DEVICES if kind not in kept),
    )

    await set_up(hass, mock_config_entry, data)

    expected = {"hub"}.union(*(ALL_DEVICES[kind] for kind in kept))
    assert serials_with_entities(hass, mock_config_entry) == expected
    assert problems(caplog) == []


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
async def test_device_missing_from_one_poll(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """Both Eddis missing from one reply cause no errors, and they are back after.

    The entities of the missing devices stay registered, and the next poll that
    has them again works as before.
    """
    coordinator = hass.data[DOMAIN][init_integration.entry_id]
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    before = serials_with_entities(hass, init_integration)

    await _poll_changed_site(hass, init_integration, without(full_site, "eddi"))
    assert coordinator.last_update_success
    assert serials_with_entities(hass, init_integration) == before

    await _poll_changed_site(hass, init_integration, full_site)
    assert coordinator.last_update_success
    assert serials_with_entities(hass, init_integration) == before
    assert problems(caplog) == []
