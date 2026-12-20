"""Test the myenergi actions (services).

Device actions (boost, stop boost, unlock) target a device's select entity.
Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new action, add a row.
"""

import pytest
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant

from custom_components.myenergi.const import DOMAIN

from . import COMMAND_ERRORS
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]
SITE = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


@SITE
@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serials", "select", "action", "data", "target", "arguments"),
    [
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_boost",
            {"amount": "44"},
            "pymyenergi.zappi.Zappi.start_boost",
            (44.0,),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_smart_boost",
            {"amount": "11", "when": "12:13:14"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (11.0, "1213"),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_stop_boost",
            {},
            "pymyenergi.zappi.Zappi.stop_boost",
            (),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_unlock",
            {},
            "pymyenergi.zappi.Zappi.unlock",
            (),
        ),
        (
            EDDIS,
            "operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": 44},
            "pymyenergi.eddi.Eddi.manual_boost",
            ("Heater 1", 44.0),
        ),
    ],
)
async def test_action_sends_command(
    hass: HomeAssistant,
    serials: list[int],
    select: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """A myenergi action sends its command to the targeted device only."""
    for serial in serials:
        entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{select}")
        await assert_command_reaches_device(
            hass,
            target,
            serial,
            arguments,
            lambda entity_id=entity_id: hass.services.async_call(
                DOMAIN,
                action,
                {ATTR_ENTITY_ID: entity_id, **data},
                blocking=True,
            ),
        )


@SITE
@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "unique_id"),
    [
        pytest.param(
            "myenergi_stop_boost",
            f"{ENTRY}-10000321-charge_mode",
            id="zappi-stop-boost-action",
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    action: str,
    unique_id: str,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        DOMAIN,
        action,
        get_entity_id(hass, SELECT_DOMAIN, unique_id),
        {},
        error,
        message,
    )
