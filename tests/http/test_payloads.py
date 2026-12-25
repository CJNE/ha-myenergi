"""Replies that differ from what the captured Zappi sends.

Source: partial_payload and malformed_or_missing. Each reply is read/status.txt
with fields changed by the test; none was captured. They show what Home
Assistant does if myenergi's undocumented API changes, not that it does.
"""

import json

import pytest
import respx
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .. import REMOVED
from .. import next_poll
from . import LAST_SEEN
from . import entity_states
from . import problems
from . import send_status
from . import set_up_cloud
from . import status_with

ZAPPI = "10000002"
HUB = "hub-test_username"

# A field of the status and the entities that need it
FIELDS = {
    "sta": ["status"],
    "pst": ["overall_status", "plug_status", "plugged_in", "is_charging"],
    "zsh": ["status_detailed", "problem"],
    "zmo": ["charge_mode"],
    "lck": [
        "charge_when_locked",
        "locked",
        "lock_when_pluggedin",
        "lock_when_unplugged",
    ],
    "mgl": ["minimum_green_level"],
    "pri": ["device_priority"],
    "phaseSetting": ["num_phases", "phase_setting_select"],
    "che": ["charge_added"],
    "sbk": ["smart_boost_amount"],
    "sbh": ["smart_boost_ready_by"],
    "ectp4": ["ct4.power"],
    "dat": ["device_data_timestamp"],
}
HUB_FIELDS = {
    "vol": ["voltage_grid"],
    "frq": ["frequency_grid"],
    "gen": ["power_generation"],
}
CASES = [(field, ZAPPI, keys) for field, keys in FIELDS.items()] + [
    (field, HUB, keys) for field, keys in HUB_FIELDS.items()
]


def _changed(before: dict, now: dict) -> dict[str, str]:
    """Return the states that differ, without the energy added up over time."""
    return {
        key: state
        for key, state in now.items()
        if state != before[key] and not key.endswith(("-energy_home", "-energy_house"))
    }


@pytest.mark.parametrize("value", [REMOVED, None], ids=["left-out", "null"])
@pytest.mark.parametrize(
    ("field", "device", "keys"), CASES, ids=list(FIELDS | HUB_FIELDS)
)
async def test_missing_field(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    field: str,
    device: str,
    keys: list[str],
    value: object,
) -> None:
    """A field that is not sent makes only its own entities unknown, never 0."""
    before = entity_states(hass, cloud_integration)

    send_status(cloud, status_with(**{field: value}))
    await next_poll(hass, freezer)

    now = entity_states(hass, cloud_integration)
    assert _changed(before, now) == {f"{device}-{key}": STATE_UNKNOWN for key in keys}
    assert problems(caplog) == []

    send_status(cloud, status_with())
    await next_poll(hass, freezer)

    assert _changed(before, entity_states(hass, cloud_integration)) == {}


@pytest.mark.parametrize("field", ["sta", "zmo", "che", "vol"])
async def test_field_of_the_wrong_type(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    field: str,
) -> None:
    """Text where a number belongs gives unknown and one warning, not one per poll."""
    before = entity_states(hass, cloud_integration)

    send_status(cloud, status_with(**{field: "abc"}))
    for _ in range(3):
        await next_poll(hass, freezer)

    changed = _changed(before, entity_states(hass, cloud_integration))
    assert set(changed.values()) == {STATE_UNKNOWN}
    [warning] = problems(caplog)
    assert f"{field}='abc'" in warning.getMessage()


@pytest.mark.parametrize("value", [REMOVED, None], ids=["left-out", "null"])
async def test_missing_grid_power_is_added_up_from_the_clamps(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    value: object,
) -> None:
    """BRITTLE: without grd, grid power silently becomes the sum of the grid clamps.

    The captured Zappi sends grd=1127 W, while its grid clamps add up to
    144 + 349 + 527 = 1020 W. The user cannot tell which of the two they see.
    """
    send_status(cloud, status_with(grd=value))
    await next_poll(hass, freezer)

    states = entity_states(hass, cloud_integration)
    assert states[f"{HUB}-power_grid"] == "1020"
    assert states[f"{HUB}-consumption_home"] == "1020"


async def test_new_fields_and_device_kinds_are_ignored(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """Fields, a device kind and an order myenergi never sent before change nothing."""
    before = entity_states(hass, cloud_integration)
    status = json.loads(status_with(newField={"nested": [1, 2]}))
    status = [{"newdevice": [{"sno": 1}]}, *reversed(status)]

    send_status(cloud, json.dumps(status))
    await next_poll(hass, freezer)

    assert _changed(before, entity_states(hass, cloud_integration)) == {}
    assert problems(caplog) == []


async def test_numbers_sent_as_text(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
) -> None:
    """A number the API starts to send as text is read the same."""
    before = entity_states(hass, cloud_integration)

    send_status(cloud, status_with(grd="1127", sta="4", zmo="1", che="6.5"))
    await next_poll(hass, freezer)

    assert _changed(before, entity_states(hass, cloud_integration)) == {}


@pytest.mark.parametrize(
    ("time", "expected"),
    [
        pytest.param("19:37:58", LAST_SEEN, id="stale"),
        pytest.param("19:00:00", "2026-12-18T19:00:00+00:00", id="older-than-before"),
    ],
)
async def test_old_reply_is_shown_as_current(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    cloud_integration: ConfigEntry,
    time: str,
    expected: str,
) -> None:
    """BRITTLE: a reply with an old time, even an older one, is taken as current.

    Only "Last seen" shows the age. Nothing is marked unavailable or refused.
    """
    send_status(cloud, status_with(tim=time, grd=999))
    freezer.tick(3600)
    await next_poll(hass, freezer)

    states = entity_states(hass, cloud_integration)
    assert states[f"{ZAPPI}-device_data_timestamp"] == expected
    assert states[f"{HUB}-power_grid"] == "999"


async def test_setup_with_nothing_but_the_serial(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: respx.MockRouter,
    mock_config_entry: ConfigEntry,
) -> None:
    """A Zappi that sends only its serial at setup gets its entities all the same.

    All but the clamp sensors, which need the clamp names, so values that arrive
    later show up without a reload.
    """
    send_status(cloud, json.dumps([{"zappi": [{"sno": int(ZAPPI)}]}]))
    await set_up_cloud(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    states = entity_states(hass, mock_config_entry)
    assert states[f"{ZAPPI}-status"] == STATE_UNKNOWN
    assert states[f"{ZAPPI}-charge_mode"] == STATE_UNKNOWN
    assert f"{ZAPPI}-ct4.power" not in states
    assert problems(caplog) == []

    send_status(cloud, status_with())
    await next_poll(hass, freezer)

    states = entity_states(hass, mock_config_entry)
    assert states[f"{ZAPPI}-status"] == "Boosting"
    assert states[f"{ZAPPI}-charge_mode"] == "Fast"
