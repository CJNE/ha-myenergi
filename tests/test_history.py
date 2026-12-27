"""Test the record of changed device values, used to learn what values mean."""

import logging

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.myenergi.diagnostics import async_get_config_entry_diagnostics

from . import find_device
from . import next_poll

# A Zappi of the default site and the mock serial it gets
ZAPPI = 10000021
ZAPPI_ALIAS = "zappi 90000004"


async def history(hass: HomeAssistant, entry: ConfigEntry) -> list[dict]:
    """Return the change history of the diagnostics download."""
    return (await async_get_config_entry_diagnostics(hass, entry))["history"]


async def test_changed_value_is_recorded(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """A changed value is in the history with its old and new value and the power."""
    assert await history(hass, init_integration) == []

    await set_device_field(ZAPPI, "sta", 3)

    [change] = await history(hass, init_integration)
    assert change["device"] == ZAPPI_ALIAS
    assert change["changed"]["sta"][1] == 3
    assert list(change["changed"]) == ["sta"]
    assert "grd" in change["power"]
    assert change["time"]


async def test_measurements_alone_are_not_recorded(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """Values that move on every poll would hide the changes that matter."""
    await set_device_field(ZAPPI, "vol", 2400)
    await set_device_field(ZAPPI, "grd", -1400)
    # Seen flipping between 4 and 8 all night on a real Zappi
    await set_device_field(ZAPPI, "rac", 8)
    await set_device_field(ZAPPI, "rrac", -8)

    assert await history(hass, init_integration) == []


async def test_new_field_is_recorded(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """A field myenergi starts to send is recorded, with no old value."""
    await set_device_field(ZAPPI, "newfield", 7)

    [change] = await history(hass, init_integration)
    assert change["changed"] == {"newfield": [None, 7]}


async def test_change_is_logged_without_serial(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field, caplog
) -> None:
    """The debug log shows the change, with the mock serial only."""
    caplog.set_level(logging.DEBUG, logger="custom_components.myenergi")

    await set_device_field(ZAPPI, "newfield", 7)

    [line] = [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.myenergi")
        and " changed: " in record.getMessage()
    ]
    assert line.startswith(f"{ZAPPI_ALIAS} changed: newfield None -> 7 (")
    assert str(ZAPPI) not in line


async def test_history_keeps_the_newest_500(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """The history cannot grow without end."""
    for value in range(502):
        await set_device_field(ZAPPI, "newfield", value)

    changes = await history(hass, init_integration)
    assert len(changes) == 500
    assert changes[-1]["changed"] == {"newfield": [500, 501]}


async def test_log_line_without_power_has_no_brackets(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field, caplog
) -> None:
    """A Harvi has no power values to add, so the line ends after the change."""
    caplog.set_level(logging.DEBUG, logger="custom_components.myenergi")

    await set_device_field(10000011, "newfield", 7)

    assert "harvi 90000003 changed: newfield None -> 7" in caplog.messages


async def test_removed_device_keeps_its_history_and_stand_in(
    hass: HomeAssistant, init_integration: ConfigEntry, set_device_field
) -> None:
    """The download still works when a device with history is no longer there."""
    await set_device_field(ZAPPI, "newfield", 7)

    # pymyenergi keeps missing devices today; do not depend on that
    del init_integration.runtime_data.devices.client.devices[ZAPPI]

    [change] = await history(hass, init_integration)
    assert change["device"] == ZAPPI_ALIAS


async def test_new_device_gets_a_number_of_its_own(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    set_device_field,
    site_data: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new device reloads the entry; the numbers then count for all devices.

    The new Zappi has the lowest serial of the two, so the other one moves up a
    number. The history starts again too, so no old line has the wrong number.
    """
    await set_device_field(ZAPPI, "newfield", 7)

    zappi = find_device(site_data, "zappi", ZAPPI)
    site_data["devices"].append({"zappi": [{**zappi, "sno": 10000000 + 5}]})
    await next_poll(hass, freezer)
    await set_device_field(ZAPPI, "newfield", 8)
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    [change] = diagnostics["history"]
    assert change["changed"] == {"newfield": [7, 8]}
    [device] = [
        device for device in diagnostics["devices"] if device.get("newfield") == 8
    ]
    assert change["device"] == f"zappi {device['sno']}"
    assert max(device["sno"] for device in diagnostics["devices"]) == 90000007
