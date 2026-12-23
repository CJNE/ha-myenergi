"""Follow a command on the polls that come after it, and log how it ended."""

import logging
from collections.abc import Callable
from datetime import timedelta

import homeassistant.util.dt as dt_util
from homeassistant.core import callback

_LOGGER: logging.Logger = logging.getLogger(__package__)

# A device has been seen to report a failure 7 minutes after the command
COMMAND_TIMEOUT = timedelta(minutes=10)
# A device's `cmt` counts up while it works on a command, then shows the result
CMT_PENDING = range(1, 253)
CMT_FAILED = 253
CMT_SUCCESS = 254


class CommandWatch:
    """One command that was sent to a device."""

    def __init__(
        self,
        device,
        setting: str,
        requested: object,
        reported: Callable[[], object] | None,
        hub_command: bool,
    ) -> None:
        """Create it before the command is sent, to know the value it replaces.

        `reported` reads the setting from the polled data; None when nothing there
        shows the result. Only hub commands show their progress in `cmt`.
        """
        self.device = device
        self.setting = setting
        self.requested = requested
        self.reported = reported
        self.hub_command = hub_command
        self.previous = reported() if reported else None
        # Values a poll may still report while the device has not acted yet
        self.stale = {self.previous}
        self.sent_at = None
        # Until the device starts on a command, `cmt` shows the previous result
        self._started = False

    def check(self, use_cmt: bool) -> bool:
        """Look at newly polled data. Return True when there is nothing to wait for."""
        data = self.device.data
        cmt = data.get("cmt") if use_cmt else None
        if cmt in CMT_PENDING:
            self._started = True
        value = self.reported() if self.reported else None
        waited = dt_util.utcnow() - self.sent_at
        seconds = int(waited.total_seconds())
        name = self.device.name
        _LOGGER.debug(
            "%s: waiting for %s %s, reports %s (cmt %s, device time %s %s, %ss)",
            name,
            self.setting,
            self.requested,
            value,
            cmt,
            data.get("dat"),
            data.get("tim"),
            seconds,
        )
        if self.reported and value == self.requested:
            _LOGGER.debug(
                "%s: %s %s confirmed after %ss", name, self.setting, value, seconds
            )
            return True
        if self.reported and value is not None and value not in self.stale:
            _LOGGER.debug(
                "%s: %s changed to %s instead of %s",
                name,
                self.setting,
                value,
                self.requested,
            )
            return True
        if self._started and cmt == CMT_FAILED:
            _LOGGER.warning(
                "%s: the device reports that %s %s failed (reports %s, %ss after "
                "the command)",
                name,
                self.setting,
                self.requested,
                value,
                seconds,
            )
            return True
        if not self.reported and self._started and cmt == CMT_SUCCESS:
            _LOGGER.debug("%s: the device reports %s done", name, self.setting)
            return True
        if waited < COMMAND_TIMEOUT:
            return False
        if self.reported:
            _LOGGER.warning(
                "%s: %s did not change to %s, still reports %s after %ss (cmt %s, "
                "device time %s %s UTC)",
                name,
                self.setting,
                self.requested,
                value,
                seconds,
                cmt,
                data.get("dat"),
                data.get("tim"),
            )
        return True


class CommandWatches:
    """The commands that are still waiting for their result."""

    def __init__(self, coordinator, entry) -> None:
        """Initialize."""
        self._coordinator = coordinator
        # Per device and setting: the command and how to stop watching it
        self._watches: dict[tuple, tuple[CommandWatch, Callable[[], None]]] = {}
        # `cmt` is one value per device, for its last hub command
        self._last_hub_command: dict[int, CommandWatch] = {}
        entry.async_on_unload(self._async_stop_all)

    @callback
    def async_add(self, watch: CommandWatch) -> None:
        """Watch a command that was just sent."""
        key = (watch.device.serial_number, watch.setting)
        if key in self._watches:
            _LOGGER.debug(
                "%s: a newer %s command took over", watch.device.name, watch.setting
            )
            older, _ = self._watches[key]
            # The device may not have acted on the older command either
            watch.stale |= older.stale
            self._async_stop(key)
        watch.sent_at = dt_util.utcnow()
        _LOGGER.debug(
            "%s: sent %s %s (was %s)",
            watch.device.name,
            watch.setting,
            watch.requested,
            watch.previous,
        )
        if watch.hub_command:
            self._last_hub_command[watch.device.serial_number] = watch

        @callback
        def check() -> None:
            if not self._coordinator.last_update_success:
                _LOGGER.debug(
                    "%s: poll failed while waiting for %s",
                    watch.device.name,
                    watch.setting,
                )
                return
            last = self._last_hub_command.get(watch.device.serial_number)
            if watch.check(use_cmt=last is watch):
                self._async_stop(key)

        self._watches[key] = (watch, self._coordinator.async_add_listener(check))

    @callback
    def _async_stop(self, key: tuple) -> None:
        _, remove_listener = self._watches.pop(key)
        remove_listener()

    @callback
    def _async_stop_all(self) -> None:
        for key in list(self._watches):
            self._async_stop(key)
