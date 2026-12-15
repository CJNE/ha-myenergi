"""Test a device that shows up in the cloud reply after setup.

Adding a device in the myenergi app does not stop the integration. Its
entities are created at setup, so they appear after the integration is
reloaded or Home Assistant restarts. That is accepted. Until then the poll
must keep working, log nothing and not duplicate any entity.
"""

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from . import load_diagnostics
from .test_missing_devices import serials_with_entities
from .test_missing_devices import without
from .test_missing_values import _poll_changed_site
from .test_missing_values import problems
from .test_missing_values import set_up

EDDIS = {"10000001", "10000002"}


def _unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Return the unique_id of every entity of the config entry."""
    return [
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    ]


@pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])
async def test_device_added_after_setup(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    mock_myenergi: None,
) -> None:
    """A device added after setup gets its entities after a reload, with no duplicates."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, without(full_site, "eddi"))
    before = _unique_ids(hass, mock_config_entry)
    assert not EDDIS & serials_with_entities(hass, mock_config_entry)

    # The Eddis show up in the next reply.
    await _poll_changed_site(hass, mock_config_entry, full_site)

    coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
    assert coordinator.last_update_success
    assert {d.serial_number for d in coordinator.client.get_devices_sync()} >= {
        10000001,
        10000002,
    }
    assert _unique_ids(hass, mock_config_entry) == before
    assert problems(caplog) == []

    with patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=full_site):
        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    after = _unique_ids(hass, mock_config_entry)
    assert EDDIS <= serials_with_entities(hass, mock_config_entry)
    assert len(after) == len(set(after))
    assert set(before) < set(after)
