"""Test what is logged about the result of a command."""

import logging
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from pymyenergi.exceptions import TimeoutException

from custom_components.myenergi import DOMAIN

from . import Cloud
from . import get_entity_id
from . import logged_problems
from . import next_poll
from . import select_charge_mode
from . import wait_five_seconds


@pytest.fixture(autouse=True)
def debug_log(caplog: pytest.LogCaptureFixture) -> None:
    """Keep the integration's debug lines."""
    caplog.set_level(logging.DEBUG, logger="custom_components.myenergi")


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the warnings and errors about commands."""
    return [record.getMessage() for record in logged_problems(caplog)]


async def set_minimum_green_level(hass: HomeAssistant, value: int) -> None:
    """Set the minimum green level of Test Zappi 1."""
    unique_id = "77889900ab-10000021-minimum_green_level"
    await hass.services.async_call(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: get_entity_id(hass, "number", unique_id), "value": value},
        blocking=True,
    )


async def test_confirmed_command(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """A change that shows is logged for debugging only."""
    await select_charge_mode(hass, "Fast")
    cloud.set_zappi("zmo", 1)

    await wait_five_seconds(hass, freezer)

    assert "Test Zappi 1: sent charge mode Fast (was Eco+)" in caplog.text
    assert "Test Zappi 1: charge mode Fast confirmed after 5s" in caplog.text
    assert warnings(caplog) == []


async def test_failure_reported_by_the_device(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """`cmt` going from counting to 253 is one warning."""
    await select_charge_mode(hass, "Fast")
    cloud.set_zappi("cmt", 5)
    await wait_five_seconds(hass, freezer)
    cloud.set_zappi("cmt", 253)
    await wait_five_seconds(hass, freezer, 2)

    assert warnings(caplog) == [
        "Test Zappi 1: the device reports that charge mode Fast failed "
        "(reports Eco+, 10s after the command)"
    ]


async def test_failure_of_an_earlier_command_is_not_reported(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """Before the device starts, `cmt` still shows the previous result."""
    cloud.set_zappi("cmt", 253)
    await select_charge_mode(hass, "Fast")

    await wait_five_seconds(hass, freezer, 3)

    assert warnings(caplog) == []


async def test_change_that_never_shows(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """After 10 minutes without the requested value there is one warning."""
    await select_charge_mode(hass, "Fast")
    await next_poll(hass, freezer, timedelta(minutes=9))
    assert warnings(caplog) == []

    await next_poll(hass, freezer, timedelta(minutes=1))
    await next_poll(hass, freezer)

    assert len(warnings(caplog)) == 1
    assert warnings(caplog)[0].startswith(
        "Test Zappi 1: charge mode did not change to Fast, still reports Eco+"
    )


async def test_value_changed_to_something_else(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """A change made elsewhere ends the wait without a warning."""
    await select_charge_mode(hass, "Fast")
    cloud.set_zappi("zmo", 4)
    await wait_five_seconds(hass, freezer)
    await next_poll(hass, freezer, timedelta(minutes=10))

    assert "charge mode changed to Stopped instead of Fast" in caplog.text
    assert warnings(caplog) == []


async def test_cmt_belongs_to_the_last_command(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """A failure is put on the last command sent to the device."""
    await select_charge_mode(hass, "Fast")
    await set_minimum_green_level(hass, 42)
    cloud.set_zappi("cmt", 5)
    await wait_five_seconds(hass, freezer)
    cloud.set_zappi("cmt", 253)
    await wait_five_seconds(hass, freezer)

    assert len(warnings(caplog)) == 1
    assert "minimum green level 42" in warnings(caplog)[0]


async def test_newer_command_takes_over(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """Only the newest value of a setting is waited for."""
    await select_charge_mode(hass, "Fast")
    await select_charge_mode(hass, "Stopped")

    await next_poll(hass, freezer, timedelta(minutes=10))

    assert "a newer charge mode command took over" in caplog.text
    assert len(warnings(caplog)) == 1
    assert "did not change to Stopped" in warnings(caplog)[0]


@pytest.mark.parametrize(("cmt", "failed"), [(253, True), (254, False)])
async def test_action_without_a_value_to_check(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
    cmt: int,
    failed: bool,
) -> None:
    """For a boost or unlock only `cmt` can show a failure."""
    unique_id = "77889900ab-10000021-charge_mode"
    await hass.services.async_call(
        DOMAIN,
        "myenergi_stop_boost",
        {ATTR_ENTITY_ID: get_entity_id(hass, "select", unique_id)},
        blocking=True,
    )
    cloud.set_zappi("cmt", 5)
    await wait_five_seconds(hass, freezer)
    cloud.set_zappi("cmt", cmt)
    await wait_five_seconds(hass, freezer)
    await next_poll(hass, freezer, timedelta(minutes=10))

    assert len(warnings(caplog)) == int(failed)


async def test_failed_poll_draws_no_conclusion(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    cloud: Cloud,
) -> None:
    """While polls fail the command is still waited for."""
    await select_charge_mode(hass, "Fast")
    cloud.error = TimeoutException()
    await wait_five_seconds(hass, freezer)

    assert "poll failed while waiting for charge mode" in caplog.text
    assert "confirmed" not in caplog.text
