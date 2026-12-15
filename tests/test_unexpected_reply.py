"""Test what happens when the cloud answers with something unexpected.

Sometimes the myenergi cloud answers with a success status but a body
pymyenergi does not expect, such as an error object instead of the list of
devices (#806). The integration must treat that like any other failed update:
entities go unavailable, one line is logged without a traceback, and
everything returns when a normal reply arrives.

The wording of the logged message is not checked: it is unclear today (#806)
and is fixed in its own thread.
"""

import copy
import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from . import load_diagnostics
from .test_unavailable import _next_update
from .test_unavailable import _problems
from .test_unavailable import _states

pytestmark = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])

ERROR_REPLY = {"status": -14, "statustext": "Service unavailable"}


def _reply_with_devices(devices) -> dict:
    """Return what MyenergiClient.fetch_data returns, with another device list."""
    reply = copy.deepcopy(load_diagnostics("eddi2_harvi2_zappi2"))
    reply["devices"] = devices
    return reply


@pytest.mark.parametrize(
    "devices",
    [
        pytest.param(ERROR_REPLY, id="error-object"),
        pytest.param("Service unavailable", id="text"),
        pytest.param(None, id="empty"),
    ],
)
async def test_unexpected_device_list(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
    devices,
) -> None:
    """A reply that is not a list of devices is one failed update, logged once."""
    before = _states(hass, init_integration)

    with patch(
        "pymyenergi.client.MyenergiClient.fetch_data",
        return_value=_reply_with_devices(devices),
    ):
        for _ in range(3):
            await _next_update(hass, init_integration)

    assert set(_states(hass, init_integration).values()) == {STATE_UNAVAILABLE}
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].exc_info is None
    assert problems[0].getMessage().startswith("Error fetching myenergi data")

    await _next_update(hass, init_integration)
    assert _states(hass, init_integration) == before


async def test_unexpected_history_reply(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
) -> None:
    """A history reply without the device's key (#806) is one failed update too."""
    with patch(
        "pymyenergi.zappi.Zappi.fetch_history_data", side_effect=KeyError("U10000021")
    ):
        await _next_update(hass, init_integration)

    assert set(_states(hass, init_integration).values()) == {STATE_UNAVAILABLE}
    problems = _problems(caplog)
    assert len(problems) == 1
    assert problems[0].levelno == logging.ERROR
    assert problems[0].exc_info is None

    await _next_update(hass, init_integration)
    assert STATE_UNAVAILABLE not in _states(hass, init_integration).values()
