"""Settings of a device: show the chosen value until myenergi reports it.

myenergi accepts a command first and sends it to the device after that, which takes
seconds and sometimes minutes. Until then its replies hold the old value. Now and
then a command does not reach the device at all.
"""

import asyncio
import logging
from abc import abstractmethod
from collections.abc import Coroutine
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import override

import homeassistant.util.dt as dt_util
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from .entity import MyenergiEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Stop waiting when myenergi has not started on a command by now. It is not sent
# again: the setting may as well have been changed back in the app.
START_LIMIT = timedelta(minutes=2)
# myenergi reports a failure after 4 to 5 minutes. After this, stop waiting and do
# not send it again: a command that is late can do harm, such as start a charge.
SEND_LIMIT = timedelta(minutes=6)
# A device that received the command reports the new value at once, or a bit later
DONE_LIMIT = timedelta(seconds=30)


@dataclass
class ChosenValue:
    """A value that was sent to myenergi, but that the device did not report yet."""

    value: Any
    # What the device may still report: the value before this one, and earlier choices
    old_values: set
    # What the device reported in the last poll
    reported: Any
    sent_at: datetime = field(default_factory=dt_util.utcnow)
    # The status is about the previous command until myenergi starts on this one
    started: bool = False
    done_at: datetime | None = None
    may_resend: bool = True
    resend: asyncio.Task | None = None


class MyenergiSettingEntity(MyenergiEntity):
    """A setting that is changed with a command to the hub."""

    _chosen: ChosenValue | None = None

    @property
    @abstractmethod
    def reported_value(self) -> Any:
        """Return the value the device reports."""

    @abstractmethod
    def set_command(self, value: Any) -> Coroutine[Any, Any, Any]:
        """Return the command that sets the value."""

    @property
    def shown_value(self) -> Any:
        """Return the chosen value while it is on its way, else the reported one."""
        if self._chosen is not None:
            return self._chosen.value
        return self.reported_value

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show what the device reports while a chosen value is on its way."""
        attributes: dict[str, Any] = super().extra_state_attributes
        if self._chosen is not None:
            attributes["reported_value"] = self._chosen.reported
        return attributes

    async def async_choose(self, value: Any) -> None:
        """Send a new value, and show it until the device reports it."""
        earlier = self._chosen
        if earlier is not None and value == earlier.value:
            # The same choice again: keep waiting as before, so that a repeating
            # automation cannot hide forever that the command does not arrive
            await self.send_command(self._async_send(value))
            return
        if earlier is None:
            reported = self.reported_value
            old_values = {reported}
        else:
            reported = earlier.reported
            old_values = earlier.old_values | {earlier.value}
            # Sending the earlier choice again could undo the new one
            earlier.may_resend = False
            if earlier.resend is not None:
                earlier.resend.cancel()

        async def send() -> Any:
            result = await self._async_send(value)
            # Without a change there is nothing to wait for
            if earlier is not None or value != reported:
                self._chosen = ChosenValue(value, old_values, reported)
            return result

        await self.send_command(send())

    async def _async_send(self, value: Any) -> Any:
        """Send the command, and once more at once when myenergi does not answer.

        Sending the same value twice is harmless. An answer that refuses the
        command is final.
        """
        try:
            return await self.set_command(value)
        except MyenergiException as err:
            is_timeout = isinstance(err, TimeoutException)
            if not is_timeout and err.code != "CONNECTION_ERROR":
                raise
        _LOGGER.debug("%s: no answer, sending %s again", self.entity_id, value)
        return await self.set_command(value)

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Compare the chosen value with what the device reports now."""
        chosen = self._chosen
        # pymyenergi fills in the chosen value itself after a command. Only a reply
        # to a poll that began later says what the device does.
        if (
            chosen is not None
            and self.coordinator.last_update_success
            and self.coordinator.poll_started_at > chosen.sent_at
            and self.device.missing_since is None
        ):
            self._check_chosen(chosen)
        super()._handle_coordinator_update()

    def _check_chosen(self, chosen: ChosenValue) -> None:
        """Decide whether to keep waiting, send once more or stop."""
        reported = chosen.reported = self.reported_value
        status = self.device.command_status
        waited = dt_util.utcnow() - chosen.sent_at
        if status == "Sending":
            chosen.started = True
        if status != "Done" or not chosen.started:
            chosen.done_at = None
        elif chosen.done_at is None:
            chosen.done_at = dt_util.utcnow()

        is_new = reported is not None and reported not in chosen.old_values
        is_chosen = reported == chosen.value
        is_done = chosen.done_at is not None and (
            is_chosen or dt_util.utcnow() - chosen.done_at >= DONE_LIMIT
        )
        has_failed = chosen.started and status == "Failed"

        if is_new or is_done:
            # It arrived, or the setting was changed in the app or on the device
            self._stop_waiting(chosen)
        elif has_failed or waited >= (SEND_LIMIT if chosen.started else START_LIMIT):
            if is_chosen:
                self._stop_waiting(chosen)
            elif has_failed and chosen.may_resend and waited < SEND_LIMIT:
                self._resend(chosen)
            else:
                self._give_up(chosen)

    def _stop_waiting(self, chosen: ChosenValue) -> None:
        _LOGGER.debug(
            "%s was set to %s, the device reports %s",
            self.entity_id,
            chosen.value,
            chosen.reported,
        )
        self._chosen = None

    def _resend(self, chosen: ChosenValue) -> None:
        chosen.may_resend = False
        chosen.resend = self.config_entry.async_create_background_task(
            self.hass, self._async_resend(chosen), f"resend {self.entity_id}"
        )

    async def _async_resend(self, chosen: ChosenValue) -> None:
        """Send the chosen value once more."""
        _LOGGER.debug("%s: sending %s again", self.entity_id, chosen.value)
        chosen.sent_at = dt_util.utcnow()
        chosen.started = False
        try:
            await self.send_command(self._async_send(chosen.value))
            chosen.sent_at = dt_util.utcnow()
        except HomeAssistantError:
            # A newer choice has its own command
            if self._chosen is chosen:
                self._give_up(chosen)
                self.async_write_ha_state()

    def _give_up(self, chosen: ChosenValue) -> None:
        _LOGGER.warning(
            "%s was set to %s, but the device still reports %s",
            self.entity_id,
            chosen.value,
            chosen.reported,
        )
        self._chosen = None
