"""Test the per-device data timestamp sensor (#805).

The myenergi cloud sends a date (`dat`) and time (`tim`) with each device's
status. When a device stops reporting, the cloud keeps sending the last
status, so the timestamp stops moving. Users alert on that.
"""

import copy
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from custom_components.myenergi import DOMAIN

from . import get_entity_id
from . import load_fixture_json

pytestmark = pytest.mark.parametrize("site", ["sites/two_of_each"])

ZAPPI_SERIAL = 10000021
ZAPPI_TIMESTAMP = ("sensor", f"77889900ab-{ZAPPI_SERIAL}-device_data_timestamp")


def zappi(data: dict) -> dict:
    """Return the status of Zappi 1 in a recorded site."""
    return next(
        item
        for group in data["devices"]
        for item in group.get("zappi", [])
        if item["sno"] == ZAPPI_SERIAL
    )


async def poll(hass: HomeAssistant, entry: ConfigEntry, data: dict) -> None:
    """Make the cloud send this data, then run the next poll."""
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


async def test_timestamp_follows_device_status(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The sensor shows dat/tim as a UTC timestamp and only changes when they do.

    A poll that returns the same status keeps the state and last_changed, so an
    automation can see that the device has stopped reporting.
    """
    entity_id = get_entity_id(hass, *ZAPPI_TIMESTAMP)
    first = hass.states.get(entity_id)
    assert first.state == "2025-01-17T13:36:15+00:00"

    data = copy.deepcopy(load_fixture_json("sites/two_of_each"))
    await poll(hass, init_integration, data)
    assert hass.states.get(entity_id).last_changed == first.last_changed

    zappi(data)["tim"] = "13:37:15"
    await poll(hass, init_integration, data)
    assert hass.states.get(entity_id).state == "2025-01-17T13:37:15+00:00"


@pytest.mark.parametrize(
    ("field", "value"),
    [("dat", None), ("tim", ""), ("tim", "not a time")],
)
async def test_timestamp_unknown_without_usable_date(
    hass: HomeAssistant, init_integration: ConfigEntry, field: str, value: str
) -> None:
    """A missing or unreadable date or time shows as unknown, not as an error."""
    data = copy.deepcopy(load_fixture_json("sites/two_of_each"))
    zappi(data)[field] = value
    await poll(hass, init_integration, data)

    assert hass.states.get(get_entity_id(hass, *ZAPPI_TIMESTAMP)).state == (
        STATE_UNKNOWN
    )
