"""Test myenergi buttons, with the Zappi "Last error" sensor that one clears."""

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from syrupy.assertion import SnapshotAssertion

from . import find_device
from . import get_entity_id
from . import snapshot_entities
from .hub_api import HubApi

ZAPPI = 10000021
OTHER_ZAPPI = 10000321
RCD_TRIPPED = 29
LOCK_FAULT = 23
DISCONNECTED = 1


def last_error(hass: HomeAssistant, serial: int = ZAPPI) -> str:
    """Return the state of a Zappi's "Last error" sensor."""
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{serial}-last_error")
    return hass.states.get(entity_id).state


def last_error_attributes(hass: HomeAssistant) -> dict:
    """Return the attributes of the Zappi's "Last error" sensor."""
    entity_id = get_entity_id(hass, "sensor", f"77889900ab-{ZAPPI}-last_error")
    return dict(hass.states.get(entity_id).attributes)


async def press_clear(hass: HomeAssistant) -> None:
    """Press "Clear last error"."""
    entity_id = get_entity_id(hass, "button", f"77889900ab-{ZAPPI}-clear_last_error")
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """Every button of the recorded site has the expected details and state."""
    await snapshot_entities(
        hass, entity_registry, snapshot, mock_config_entry, Platform.BUTTON
    )


@pytest.mark.usefixtures("init_integration")
async def test_last_error_stays_after_the_fault(
    hass: HomeAssistant, set_device_field
) -> None:
    """The last error stays readable when the Zappi has recovered."""
    assert last_error(hass) == "No error"

    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    assert last_error(hass) == "RCD tripped"
    assert last_error(hass, OTHER_ZAPPI) == "No error"

    await set_device_field(ZAPPI, "zsh", DISCONNECTED)
    assert last_error(hass) == "RCD tripped"

    await set_device_field(ZAPPI, "zsh", LOCK_FAULT)
    assert last_error(hass) == "Lock fault"


async def test_last_error_survives_a_restart(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """The last error is still there after the integration starts again."""
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await set_device_field(ZAPPI, "zsh", DISCONNECTED)

    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert last_error(hass) == "RCD tripped"


@pytest.mark.usefixtures("init_integration")
async def test_clear_last_error(hass: HomeAssistant, set_device_field) -> None:
    """The button clears the error of its own Zappi only."""
    for serial in (ZAPPI, OTHER_ZAPPI):
        await set_device_field(serial, "zsh", RCD_TRIPPED)
        await set_device_field(serial, "zsh", DISCONNECTED)

    await press_clear(hass)

    assert last_error(hass) == "No error"
    assert last_error(hass, OTHER_ZAPPI) == "RCD tripped"


@pytest.mark.usefixtures("init_integration")
async def test_clear_during_a_fault(hass: HomeAssistant, set_device_field) -> None:
    """A fault that is still there comes back on the next poll."""
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await press_clear(hass)
    assert last_error(hass) == "No error"

    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    assert last_error(hass) == "RCD tripped"


async def test_last_error_tells_when_the_fault_appeared(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The time stays that of the first report, over polls and a restart."""
    assert "time" not in last_error_attributes(hass)

    freezer.move_to("2026-03-01 12:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    appeared = last_error_attributes(hass)["time"]
    assert appeared.hour == 12
    freezer.move_to("2026-03-01 13:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await set_device_field(ZAPPI, "zsh", DISCONNECTED)
    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert last_error_attributes(hass)["time"] == appeared

    await press_clear(hass)

    assert "time" not in last_error_attributes(hass)


async def test_last_error_time_moves_when_the_fault_returns(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The same fault after a recovery is a new occurrence with a new time."""
    freezer.move_to("2026-03-01 12:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await set_device_field(ZAPPI, "zsh", DISCONNECTED)
    freezer.move_to("2026-03-01 14:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)

    assert last_error_attributes(hass)["time"].hour == 14


async def test_last_error_time_survives_a_restart_while_unavailable(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A restart while the sensor is unavailable keeps the time of the error."""
    freezer.move_to("2026-03-01 12:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await set_device_field(ZAPPI, "zsh", DISCONNECTED)
    coordinator = init_integration.runtime_data.devices
    coordinator.async_set_update_error(UpdateFailed("cloud down"))
    assert last_error(hass) == STATE_UNAVAILABLE

    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert last_error_attributes(hass)["time"].hour == 12


async def test_last_error_time_moves_for_a_fault_after_a_restart(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    site_data: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A fault that had ended before a restart is new when it shows up after it."""
    freezer.move_to("2026-03-01 12:00:00+00:00")
    await set_device_field(ZAPPI, "zsh", RCD_TRIPPED)
    await set_device_field(ZAPPI, "zsh", DISCONNECTED)
    await hass.config_entries.async_unload(init_integration.entry_id)
    find_device(site_data, "zappi", ZAPPI)["zsh"] = RCD_TRIPPED
    freezer.move_to("2026-03-01 14:00:00+00:00")
    await hass.config_entries.async_setup(init_integration.entry_id)
    await hass.async_block_till_done()

    assert last_error_attributes(hass)["time"].hour == 14
