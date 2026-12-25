"""A Zappi on its own, from the replies captured from a real one (read/).

Source: zappi_live_sanitized. No mock stands between pymyenergi and Home
Assistant, so these tests catch a change in either.
"""

from datetime import UTC
from datetime import datetime

import pytest
import respx
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi.const import PLATFORMS
from custom_components.myenergi.coordinator import MyenergiDataUpdateCoordinator

from .. import next_poll
from .. import snapshot_entities
from . import entity_states
from . import logged_in_requests
from . import problems
from . import send_status
from . import status_with

# A little after the captured status, on the day of the captured history
CAPTURED = datetime(2026, 12, 18, 19, 40, tzinfo=UTC)


@pytest.fixture
def capture_time(freezer: FrozenDateTimeFactory) -> None:
    """Set the clock to when the replies were captured."""
    freezer.move_to(CAPTURED)


def _from_cloud(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the states, without the energy the integration adds up over time."""
    return {
        key: state
        for key, state in entity_states(hass, entry).items()
        if not key.endswith(("-energy_home", "-energy_house"))
    }


# Switches are only made for a Libbi
@pytest.mark.parametrize(
    "platform", [platform for platform in PLATFORMS if platform != Platform.SWITCH]
)
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    capture_time: None,
    cloud: respx.MockRouter,
    mock_config_entry: ConfigEntry,
    platform: Platform,
) -> None:
    """Every entity of a real Zappi: unique_id, unit, device class and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, platform
    )


async def test_devices(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
    capture_time: None,
    cloud_integration: ConfigEntry,
) -> None:
    """A lone Zappi gives the hub, the Zappi and its clamps, and nothing else."""
    pytest.importorskip("pytest_homeassistant")
    devices = dr.async_entries_for_config_entry(
        device_registry, cloud_integration.entry_id
    )

    assert sorted(device.name for device in devices) == snapshot(name="names")
    for device in devices:
        assert device == snapshot(name=device.name)


async def test_reload_and_unload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    capture_time: None,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A reload gives the same entities; after an unload nothing is polled."""
    assert isinstance(cloud_integration.runtime_data, MyenergiDataUpdateCoordinator)
    before = entity_states(hass, cloud_integration)

    assert await hass.config_entries.async_reload(cloud_integration.entry_id)
    await hass.async_block_till_done()
    assert entity_states(hass, cloud_integration) == before

    assert await hass.config_entries.async_unload(cloud_integration.entry_id)
    await hass.async_block_till_done()
    assert cloud_integration.state is ConfigEntryState.NOT_LOADED
    assert set(entity_states(hass, cloud_integration).values()) == {STATE_UNAVAILABLE}
    sent = len(logged_in_requests(cloud))
    await next_poll(hass, freezer)
    assert len(logged_in_requests(cloud)) == sent


async def test_unchanged_polls(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    capture_time: None,
    cloud_integration: ConfigEntry,
) -> None:
    """The same reply again and again changes no state and logs nothing."""
    before = _from_cloud(hass, cloud_integration)
    caplog.clear()

    for _ in range(3):
        await next_poll(hass, freezer)

    assert _from_cloud(hass, cloud_integration) == before
    assert problems(caplog) == []


async def test_changed_values(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    capture_time: None,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """Only what the new reply changes is changed: here the car starts charging.

    The charging reply is app_derived: no charging Zappi was captured over HTTP.
    """
    before = _from_cloud(hass, cloud_integration)

    # Charging state C2, 1400 W on the first internal clamp and as much more
    # from the grid
    send_status(cloud, status_with(pst="C2", sta=3, ectp1=1400, che=7.1, grd=2527))
    await next_poll(hass, freezer)

    now = _from_cloud(hass, cloud_integration)
    changed = {key: now[key] for key in now if now[key] != before[key]}
    zappi, hub = "10000002", "hub-test_username"
    assert changed == {
        f"{zappi}-status": "Charging",
        f"{zappi}-overall_status": "Charging",
        f"{zappi}-plug_status": "Charging",
        f"{zappi}-plugged_in": "on",
        f"{zappi}-is_charging": "on",
        f"{zappi}-charge_added": "7.1",
        f"{zappi}-ct1.power": "1400",
        f"{zappi}-power-ct_internal_load": "1400",
        f"{hub}-power_charging": "1400",
        f"{hub}-power_grid": "2527",
        f"{hub}-power_import": "2527",
    }
