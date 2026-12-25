"""Fixtures of the HTTP tests."""

from collections.abc import Iterator

import pytest
import respx
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from . import SERVER
from . import ZAPPI
from . import body
from . import login_then
from . import set_up_cloud


@pytest.fixture
def cloud() -> Iterator[respx.MockRouter]:
    """Fake the myenergi cloud with the captured replies of read/ and write/.

    The routes are named after what they answer. A test makes the cloud fail by
    changing one of them.
    """
    with respx.mock(assert_all_called=False) as router:
        router.get("https://director.myenergi.net/cgi-jstatus-E", name="director").mock(
            side_effect=login_then(body("read/director.txt"), server=SERVER)
        )
        # Any myenergi server answers; the director decides which one is used.
        server = {"host__regex": r"s\d+\.myenergi\.net"}
        router.get(path="/cgi-get-app-key-", name="keys", **server).mock(
            side_effect=login_then(body("read/keys.txt"))
        )
        router.get(path="/cgi-jstatus-*", name="status", **server).mock(
            side_effect=login_then(body("read/status.txt"))
        )
        # The history is asked for the current day, which is not fixed.
        router.get(
            path__startswith=f"/cgi-jdayhour-Z{ZAPPI}-", name="history", **server
        ).mock(side_effect=login_then(body("read/history.txt")))
        # The command to set the charge mode to 2, Eco.
        router.get(
            path=f"/cgi-zappi-mode-Z{ZAPPI}-2-0-0-0000", name="command", **server
        ).mock(side_effect=login_then(body("write/command.txt")))
        yield router


@pytest.fixture
async def cloud_integration(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, cloud: respx.MockRouter
) -> ConfigEntry:
    """Set up the integration against the fake cloud."""
    await set_up_cloud(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    return mock_config_entry
