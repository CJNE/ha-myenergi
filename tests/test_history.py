"""Test the record of changed device values, used to learn what values mean."""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.myenergi.diagnostics import async_get_config_entry_diagnostics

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
