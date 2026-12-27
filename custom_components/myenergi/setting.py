"""Settings of a device: show the chosen value until myenergi reports it.

myenergi accepts a command first and sends it to the device after that, which takes
seconds and sometimes minutes. Until then its replies hold the old value. Now and
then a command does not reach the device at all.
"""

import asyncio
import logging
from collections.abc import Callable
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
from homeassistant.helpers.entity import EntityDescription
from pymyenergi.base_device import BaseDevice
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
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

    # What the user chose
    value: Any
    # What the device may still report: the value before this one, and earlier choices
    old_values: set[Any]
    # What the device reported in the last poll
    reported: Any
    sent_at: datetime = field(default_factory=dt_util.utcnow)
    # The status is about the previous command until myenergi starts on this one
    started: bool = False
    # Since when myenergi reports the command as done
    done_at: datetime | None = None
    # A command is sent again once at most
    may_resend: bool = True
    # The task that is sending it again
    resend: asyncio.Task[None] | None = None


@dataclass(frozen=True, kw_only=True)
class MyenergiSettingDescription(EntityDescription):
    """Describe a setting. The functions get the pymyenergi device."""

    # Reads the value the device reports, None when it is not known
    value_fn: Callable[[Any], Any]
    # Gives the command that sets the value
    set_fn: Callable[[Any, Any], Coroutine[Any, Any, Any]]


class MyenergiSettingEntity(MyenergiEntity):
    """A setting that is changed with a command to the hub."""

    entity_description: MyenergiSettingDescription
    _chosen: ChosenValue | None = None

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        device: BaseDevice,
        config_entry: MyenergiConfigEntry,
        description: MyenergiSettingDescription,
    ) -> None:
        super().__init__(coordinator, device, config_entry)
        self.entity_description = description
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-{description.key}"
        )

    @property
    def reported_value(self) -> Any:
        """Return the value the device reports."""
        return self.entity_description.value_fn(self.device)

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

        # send_command writes the state once the command is accepted, so the choice
        # has to be stored before it returns. A failed command stores nothing.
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
            return await self.entity_description.set_fn(self.device, value)
        except MyenergiException as err:
            is_timeout = isinstance(err, TimeoutException)
            if not is_timeout and err.code != "CONNECTION_ERROR":
                raise
        _LOGGER.debug("%s: no answer, sending %s again", self.entity_id, value)
        return await self.entity_description.set_fn(self.device, value)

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
        now = dt_util.utcnow()
        reported = self.reported_value
        chosen.reported = reported
        status = self.device.command_status
        if status == "Sending":
            chosen.started = True
        if not chosen.started or status != "Done":
            chosen.done_at = None
        elif chosen.done_at is None:
            chosen.done_at = now

        is_chosen = reported == chosen.value
        # A value that is neither old nor missing: it arrived, or the setting was
        # changed in the app or on the device
        is_new = reported is not None and reported not in chosen.old_values
        is_done = chosen.done_at is not None and (
            is_chosen or now - chosen.done_at >= DONE_LIMIT
        )
        if is_new or is_done:
            self._stop_waiting(chosen)
            return

        waited = now - chosen.sent_at
        has_failed = chosen.started and status == "Failed"
        time_limit = SEND_LIMIT if chosen.started else START_LIMIT
        if not has_failed and waited < time_limit:
            return

        if is_chosen:
            # A choice for an earlier value, which the device still has
            self._stop_waiting(chosen)
        elif has_failed and chosen.may_resend and waited < SEND_LIMIT:
            self._resend(chosen)
        else:
            self._give_up(chosen)

    def _stop_waiting(self, chosen: ChosenValue) -> None:
        """Show the reported value again."""
        _LOGGER.debug(
            "%s was set to %s, the device reports %s",
            self.entity_id,
            chosen.value,
            chosen.reported,
        )
        self._chosen = None

    def _resend(self, chosen: ChosenValue) -> None:
        """Send the chosen value again, without holding up the poll."""
        chosen.may_resend = False
        chosen.resend = self.config_entry.async_create_background_task(
            self.hass, self._async_resend(chosen), f"resend {self.entity_id}"
        )

    async def _async_resend(self, chosen: ChosenValue) -> None:
        """Send the chosen value once more."""
        _LOGGER.debug("%s: sending %s again", self.entity_id, chosen.value)
        # Wait anew from here, so a poll during the send does not give up
        chosen.sent_at = dt_util.utcnow()
        chosen.started = False
        try:
            await self.send_command(self._async_send(chosen.value))
            # Only polls that start from now on can tell what happened
            chosen.sent_at = dt_util.utcnow()
        except HomeAssistantError:
            # A newer choice has its own command
            if self._chosen is chosen:
                self._give_up(chosen)
                self.async_write_ha_state()

    def _give_up(self, chosen: ChosenValue) -> None:
        """Show the reported value again, and warn that the choice did not arrive."""
        _LOGGER.warning(
            "%s was set to %s, but the device still reports %s",
            self.entity_id,
            chosen.value,
            chosen.reported,
        )
        self._chosen = None
