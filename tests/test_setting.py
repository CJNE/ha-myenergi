"""Test that a chosen setting is shown until the device reports it."""

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from . import async_fire_time_changed
from . import find_device
from . import get_entity_id
from . import logged_problems
from . import next_poll
from .hub_api import COMMANDS
from .hub_api import HubApi

ZAPPI = 10000021
EDDI = 10000001
LIBBI = 10000041
SENDING, FAILED, DONE = 7, 253, 254
FAST, ECO_PLUS, STOPPED = 1, 3, 4


class Zappi:
    """Test Zappi 1, which starts in Eco+ mode, and its charging mode select."""

    def __init__(
        self, hass: HomeAssistant, freezer: FrozenDateTimeFactory, hub: HubApi
    ) -> None:
        """Find the select."""
        self.hass = hass
        self.freezer = freezer
        self.hub = hub
        self.entity_id = get_entity_id(
            hass, "select", f"77889900ab-{ZAPPI}-charge_mode"
        )

    async def choose(self, option: str) -> None:
        """Choose a mode in Home Assistant."""
        await self.hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": self.entity_id, "option": option},
            blocking=True,
        )

    async def reports(self, zmo: int, cmt: int, after: int = 60) -> str:
        """Let the Zappi report a mode and command status; return the shown mode."""
        find_device(self.hub.site, "zappi", ZAPPI).update(zmo=zmo, cmt=cmt)
        await next_poll(self.hass, self.freezer, timedelta(seconds=after))
        return self.shown

    @property
    def shown(self) -> str:
        """Return the mode that Home Assistant shows."""
        return self.hass.states.get(self.entity_id).state

    @property
    def reported(self) -> str | None:
        """Return the attribute that is there while a mode is on its way."""
        return self.hass.states.get(self.entity_id).attributes.get("reported_value")

    @property
    def commands(self) -> list[str]:
        """Return the modes sent to the hub, oldest first, such as "Z10000021-1"."""
        return [
            url.removeprefix("/cgi-zappi-mode-").removesuffix("-0-0-0000")
            for url in self.hub.requests
            if url.startswith(COMMANDS)
        ]


@pytest.fixture
def zappi(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
) -> Zappi:
    """Return the Zappi of the site that is set up."""
    return Zappi(hass, freezer, mock_myenergi)


async def test_old_value_does_not_come_back(zappi: Zappi) -> None:
    """The chosen mode stays while the cloud still reports the old one."""
    await zappi.choose("Fast")
    assert (zappi.shown, zappi.reported) == ("Fast", "Eco+")

    assert await zappi.reports(ECO_PLUS, DONE, after=5) == "Fast"
    assert await zappi.reports(ECO_PLUS, SENDING, after=5) == "Fast"
    assert zappi.reported == "Eco+"

    assert await zappi.reports(FAST, DONE, after=5) == "Fast"
    assert zappi.reported is None
    assert zappi.commands == [f"Z{ZAPPI}-1"]

    # The wait is over: a change made in the app shows at the next poll
    assert await zappi.reports(ECO_PLUS, DONE) == "Eco+"


async def test_change_made_elsewhere_shows_at_once(zappi: Zappi) -> None:
    """Another mode than the old or the chosen one comes from the app or the Zappi."""
    await zappi.choose("Fast")
    assert await zappi.reports(STOPPED, SENDING) == "Stopped"

    await zappi.reports(STOPPED, FAILED)
    assert zappi.commands == [f"Z{ZAPPI}-1"]


async def test_failed_command_is_sent_once_more(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """When myenergi reports a failure, the second try can still succeed."""
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING)
    assert await zappi.reports(ECO_PLUS, FAILED) == "Fast"
    assert zappi.commands == [f"Z{ZAPPI}-1"] * 2

    # Still the result of the first try
    assert await zappi.reports(ECO_PLUS, FAILED, after=5) == "Fast"
    assert await zappi.reports(ECO_PLUS, SENDING) == "Fast"
    assert await zappi.reports(FAST, DONE) == "Fast"
    assert zappi.reported is None
    assert zappi.commands == [f"Z{ZAPPI}-1"] * 2
    assert logged_problems(caplog) == []


async def test_gives_up_after_the_second_failure(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """A command that fails twice shows the real mode again, with one warning."""
    await zappi.choose("Fast")
    for _ in range(2):
        await zappi.reports(ECO_PLUS, SENDING)
        await zappi.reports(ECO_PLUS, FAILED)

    assert (zappi.shown, zappi.reported) == ("Eco+", None)
    await zappi.reports(ECO_PLUS, FAILED)
    assert zappi.commands == [f"Z{ZAPPI}-1"] * 2
    assert [record.message for record in logged_problems(caplog)] == [
        f"{zappi.entity_id} was set to Fast, but the device still reports Eco+"
    ]


async def test_command_that_never_starts_is_not_sent_again(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """Without a failure, the mode may have been changed back in the app."""
    await zappi.choose("Fast")
    assert await zappi.reports(ECO_PLUS, DONE) == "Fast"

    assert await zappi.reports(ECO_PLUS, DONE) == "Eco+"
    assert zappi.commands == [f"Z{ZAPPI}-1"]
    assert len(logged_problems(caplog)) == 1


async def test_reply_without_a_command_status_ends_the_wait(zappi: Zappi) -> None:
    """Without `cmt` the wait still ends, and nothing is sent again."""
    await zappi.choose("Fast")
    find_device(zappi.hub.site, "zappi", ZAPPI).pop("cmt")
    for _ in range(2):
        await next_poll(zappi.hass, zappi.freezer)

    assert zappi.shown == "Eco+"
    assert zappi.commands == [f"Z{ZAPPI}-1"]


async def test_same_choice_twice_still_arrives(zappi: Zappi) -> None:
    """After a double tap, a change back in the app is accepted as usual."""
    await zappi.choose("Fast")
    await zappi.choose("Fast")
    await zappi.reports(FAST, DONE, after=5)
    assert zappi.reported is None

    assert await zappi.reports(ECO_PLUS, DONE) == "Eco+"
    await zappi.reports(ECO_PLUS, DONE, after=180)
    assert zappi.commands == [f"Z{ZAPPI}-1"] * 2


async def test_repeating_automation_does_not_hide_a_failure(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """Choosing the same mode each minute does not start the wait again."""
    for _ in range(4):
        await zappi.choose("Fast")
        await zappi.reports(ECO_PLUS, SENDING)
    # The first try fails, then the second
    await zappi.reports(ECO_PLUS, FAILED)
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING)
    await zappi.choose("Fast")

    assert await zappi.reports(ECO_PLUS, FAILED) == "Eco+"
    assert len(logged_problems(caplog)) == 1


async def test_old_value_set_again_in_the_app(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """A mode that arrived and was changed back is not sent again."""
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING, after=5)
    # The device may be a moment later than the command status
    assert await zappi.reports(ECO_PLUS, DONE, after=5) == "Fast"

    assert await zappi.reports(ECO_PLUS, DONE) == "Eco+"
    assert zappi.commands == [f"Z{ZAPPI}-1"]
    assert logged_problems(caplog) == []


async def test_stops_waiting_after_six_minutes(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """A command that never ends is not sent again, so it cannot arrive much later."""
    await zappi.choose("Fast")
    for _ in range(5):
        assert await zappi.reports(ECO_PLUS, SENDING) == "Fast"

    assert await zappi.reports(ECO_PLUS, SENDING) == "Eco+"
    assert zappi.commands == [f"Z{ZAPPI}-1"]
    assert len(logged_problems(caplog)) == 1


async def test_not_sent_again_after_an_outage(zappi: Zappi) -> None:
    """After a long outage an old command could start a charge nobody expects."""
    await zappi.choose("Fast")
    devices = zappi.hub.site["devices"]
    zappi.hub.site["devices"] = None
    for _ in range(10):
        await next_poll(zappi.hass, zappi.freezer)
    assert zappi.shown == "unavailable"

    zappi.hub.site["devices"] = devices
    assert await zappi.reports(ECO_PLUS, FAILED) == "Eco+"
    assert zappi.commands == [f"Z{ZAPPI}-1"]


async def test_reply_without_the_device_confirms_nothing(zappi: Zappi) -> None:
    """pymyenergi keeps the chosen mode in old data; that is not what the Zappi says."""
    await zappi.choose("Fast")
    group = next(group for group in zappi.hub.site["devices"] if "zappi" in group)
    devices, group["zappi"] = group["zappi"], []
    await next_poll(zappi.hass, zappi.freezer, timedelta(seconds=5))
    assert (zappi.shown, zappi.reported) == ("Fast", "Eco+")

    group["zappi"] = devices
    assert await zappi.reports(ECO_PLUS, SENDING, after=5) == "Fast"


async def test_poll_that_was_already_running_confirms_nothing(zappi: Zappi) -> None:
    """A command during the read of today's energy is not seen by that poll."""

    async def choose_fast(*args) -> None:
        await zappi.choose("Fast")

    with patch(
        "pymyenergi.client.MyenergiClient.refresh_history",
        side_effect=choose_fast,
    ):
        await next_poll(zappi.hass, zappi.freezer, timedelta(minutes=5))

    assert (zappi.shown, zappi.reported) == ("Fast", "Eco+")
    assert await zappi.reports(ECO_PLUS, SENDING, after=5) == "Fast"


async def test_new_choice_replaces_the_one_on_its_way(zappi: Zappi) -> None:
    """The latest choice shows, also when the earlier one still arrives first."""
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING, after=5)
    await zappi.choose("Stopped")

    assert (zappi.shown, zappi.reported) == ("Stopped", "Eco+")
    assert await zappi.reports(FAST, SENDING, after=5) == "Stopped"
    assert await zappi.reports(STOPPED, DONE, after=5) == "Stopped"
    assert zappi.reported is None


async def test_back_to_the_first_value(zappi: Zappi) -> None:
    """The old mode in a reply does not confirm a choice for that same mode."""
    await zappi.choose("Fast")
    await zappi.choose("Eco+")

    assert await zappi.reports(ECO_PLUS, SENDING, after=5) == "Eco+"
    assert zappi.reported == "Eco+"
    # The first command arrives late
    assert await zappi.reports(FAST, SENDING, after=5) == "Eco+"
    assert await zappi.reports(ECO_PLUS, DONE, after=5) == "Eco+"
    assert zappi.reported is None


@pytest.mark.parametrize("cmt", [FAILED, SENDING])
async def test_back_to_the_first_value_that_does_not_arrive(
    zappi: Zappi, caplog: pytest.LogCaptureFixture, cmt: int
) -> None:
    """The device has the chosen mode already, so there is nothing to send or warn."""
    await zappi.choose("Fast")
    await zappi.choose("Eco+")
    await zappi.reports(ECO_PLUS, SENDING, after=5)
    for _ in range(6):
        await zappi.reports(ECO_PLUS, cmt)

    assert (zappi.shown, zappi.reported) == ("Eco+", None)
    assert zappi.commands == [f"Z{ZAPPI}-1", f"Z{ZAPPI}-3"]
    assert logged_problems(caplog) == []


async def test_new_choice_stops_the_second_try(zappi: Zappi) -> None:
    """A second try that is still being sent makes way for a newer choice."""
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING)
    is_sending = asyncio.Event()

    async def hang(*args) -> None:
        is_sending.set()
        await asyncio.Event().wait()

    with patch("pymyenergi.zappi.Zappi.set_charge_mode", side_effect=hang):
        find_device(zappi.hub.site, "zappi", ZAPPI)["cmt"] = FAILED
        zappi.freezer.tick(60)
        async_fire_time_changed(zappi.hass)
        await is_sending.wait()
    await zappi.choose("Stopped")
    # Waits forever when the second try is not stopped
    await zappi.hass.async_block_till_done(wait_background_tasks=True)

    assert zappi.shown == "Stopped"
    assert zappi.commands == [f"Z{ZAPPI}-1", f"Z{ZAPPI}-4"]


async def test_choosing_the_current_value_waits_for_nothing(zappi: Zappi) -> None:
    """The command is sent, as before, but there is no change to wait for."""
    await zappi.choose("Eco+")

    assert zappi.commands == [f"Z{ZAPPI}-3"]
    assert (zappi.shown, zappi.reported) == ("Eco+", None)
    assert await zappi.reports(FAST, DONE) == "Fast"


@pytest.mark.parametrize(
    ("error", "tries"),
    [
        pytest.param(TimeoutException(), 2, id="timeout"),
        pytest.param(MyenergiException("CONNECTION_ERROR"), 2, id="no-connection"),
        pytest.param(MyenergiException(500), 1, id="http-error"),
        pytest.param(MyenergiException("COMMAND_REFUSED_3"), 1, id="refused"),
    ],
)
async def test_only_a_missing_answer_is_tried_again(
    zappi: Zappi, error: MyenergiException, tries: int
) -> None:
    """Without an answer the command is sent twice; then the user gets the error."""
    with (
        patch.object(zappi.hub, "answer", side_effect=error) as answer,
        pytest.raises(HomeAssistantError),
    ):
        await zappi.choose("Fast")

    assert answer.call_count == tries
    assert (zappi.shown, zappi.reported) == ("Eco+", None)


async def test_second_try_after_a_missing_answer(zappi: Zappi) -> None:
    """The user does not notice a single missing answer."""
    with patch.object(
        zappi.hub, "answer", side_effect=[TimeoutException(), {"status": 0}]
    ) as answer:
        await zappi.choose("Fast")

    assert answer.call_count == 2
    assert zappi.shown == "Fast"
    assert await zappi.reports(FAST, DONE, after=5) == "Fast"
    assert zappi.reported is None


async def test_boost_is_never_tried_again(zappi: Zappi) -> None:
    """A boost that did arrive without an answer must not be sent twice."""
    with (
        patch.object(zappi.hub, "answer", side_effect=TimeoutException()) as answer,
        pytest.raises(HomeAssistantError),
    ):
        await zappi.hass.services.async_call(
            "myenergi",
            "myenergi_boost",
            {"entity_id": zappi.entity_id, "amount": 5},
            blocking=True,
        )

    assert answer.call_count == 1


async def test_failed_choice_keeps_the_earlier_one(zappi: Zappi) -> None:
    """A choice that myenergi did not accept is never shown."""
    await zappi.choose("Fast")
    with (
        patch.object(zappi.hub, "answer", side_effect=TimeoutException()),
        pytest.raises(HomeAssistantError),
    ):
        await zappi.choose("Stopped")

    assert zappi.shown == "Fast"


async def test_second_try_that_cannot_be_sent(
    zappi: Zappi, caplog: pytest.LogCaptureFixture
) -> None:
    """The real mode shows when myenergi does not accept the second try."""
    await zappi.choose("Fast")
    await zappi.reports(ECO_PLUS, SENDING)
    answer = zappi.hub.answer

    def refuse_commands(url: str) -> Any:
        if url.startswith(COMMANDS):
            raise TimeoutException
        return answer(url)

    with patch.object(zappi.hub, "answer", side_effect=refuse_commands):
        assert await zappi.reports(ECO_PLUS, FAILED) == "Eco+"
    assert len(logged_problems(caplog)) == 1


async def test_unload_stops_waiting(
    zappi: Zappi, init_integration: ConfigEntry
) -> None:
    """An entry that is unloaded sends nothing again."""
    await zappi.choose("Fast")
    assert await zappi.hass.config_entries.async_unload(init_integration.entry_id)
    await zappi.reports(ECO_PLUS, FAILED, after=600)
    assert zappi.commands == [f"Z{ZAPPI}-1"]


@pytest.mark.parametrize(
    ("domain", "serial", "key", "service", "data", "chosen", "old", "field", "new"),
    [
        pytest.param(
            "select",
            ZAPPI,
            "phase_setting_select",
            "select_option",
            {"option": "auto"},
            "auto",
            "3",
            "phaseSetting",
            "AUTO",
            id="phase-switching",
        ),
        pytest.param(
            "select",
            EDDI,
            "operating_mode",
            "select_option",
            {"option": "Stopped"},
            "Stopped",
            "Normal",
            "sta",
            6,
            id="eddi-operating-mode",
        ),
        pytest.param(
            "number",
            ZAPPI,
            "minimum_green_level",
            "set_value",
            {"value": 99},
            "99",
            100,
            "mgl",
            99,
            id="minimum-green-level",
        ),
        pytest.param(
            "number",
            ZAPPI,
            "device_priority",
            "set_value",
            {"value": 2},
            "2",
            1,
            "pri",
            2,
            id="device-priority",
        ),
        pytest.param(
            "number",
            EDDI,
            "heater_priority",
            "set_value",
            {"value": 2},
            "2",
            1,
            "hpri",
            2,
            id="heater-priority",
        ),
    ],
)
async def test_every_setting_waits_for_the_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
    domain: str,
    serial: int,
    key: str,
    service: str,
    data: dict,
    chosen: str,
    old: str | int,
    field: str,
    new: str | int,
) -> None:
    """The other settings show the chosen value until the device reports it too."""
    entity_id = get_entity_id(hass, domain, f"77889900ab-{serial}-{key}")
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )
    await next_poll(hass, freezer, timedelta(seconds=5))
    state = hass.states.get(entity_id)
    assert (state.state, state.attributes["reported_value"]) == (chosen, old)

    kind = "eddi" if serial == EDDI else "zappi"
    find_device(mock_myenergi.site, kind, serial)[field] = new
    await next_poll(hass, freezer, timedelta(seconds=5))
    state = hass.states.get(entity_id)
    assert state.state == chosen
    assert "reported_value" not in state.attributes


async def test_reply_without_the_phase_setting(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
) -> None:
    """A field that is left out once says nothing about the chosen value."""
    entity_id = get_entity_id(
        hass, "select", f"77889900ab-{ZAPPI}-phase_setting_select"
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "auto"},
        blocking=True,
    )
    find_device(mock_myenergi.site, "zappi", ZAPPI).pop("phaseSetting")
    await next_poll(hass, freezer, timedelta(seconds=5))

    assert hass.states.get(entity_id).state == "auto"


@pytest.mark.parametrize("site", ["libbi1"])
async def test_libbi_mode_waits_for_the_device(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
) -> None:
    """The chosen mode stays until the Libbi reports it; an unknown one is no answer."""
    entity_id = get_entity_id(hass, "select", f"77889900ab-{LIBBI}-operating_mode")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "Stopped"},
        blocking=True,
    )
    libbi = find_device(mock_myenergi.site, "libbi", LIBBI)
    for lmo, reported in (("BALANCE", "Normal"), ("NEW", None)):
        libbi["lmo"] = lmo
        await next_poll(hass, freezer, timedelta(seconds=5))
        state = hass.states.get(entity_id)
        assert (state.state, state.attributes["reported_value"]) == (
            "Stopped",
            reported,
        )

    libbi["lmo"] = "STOP"
    await next_poll(hass, freezer, timedelta(seconds=5))
    state = hass.states.get(entity_id)
    assert state.state == "Stopped"
    assert "reported_value" not in state.attributes


@pytest.mark.parametrize("site", ["libbi1"])
async def test_priority_without_a_command_status(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When a Libbi leaves out `cmt`, the chosen priority shows for two minutes at most."""
    libbi = next(
        group["libbi"] for group in mock_myenergi.site["devices"] if "libbi" in group
    )
    serial, old = libbi[0]["sno"], libbi[0]["pri"]
    libbi[0].pop("cmt", None)
    entity_id = get_entity_id(hass, "number", f"77889900ab-{serial}-device_priority")
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": old + 1}, blocking=True
    )
    await next_poll(hass, freezer, timedelta(seconds=60))
    assert hass.states.get(entity_id).state == str(old + 1)

    await next_poll(hass, freezer, timedelta(seconds=60))
    assert hass.states.get(entity_id).state == str(old)
    assert sum(url.startswith(COMMANDS) for url in mock_myenergi.requests) == 1
    assert len(logged_problems(caplog)) == 1
