"""Record which device values change, to learn what the myenergi values mean."""

import logging
from collections import deque
from collections.abc import Iterable

import homeassistant.util.dt as dt_util
from pymyenergi.base_device import BaseDevice

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Users post diagnostics and logs in public issues. Device serial numbers identify
# an install, and the hub serial is the myenergi login name, so each device is
# shown with a mock serial instead: 90000001, 90000002, ... numbered in order of
# the real serials when first seen.
FIRST_MOCK_SERIAL = 90000001

HISTORY_SIZE = 500

# Added to each change, as it often explains why a value changed
CONTEXT_FIELDS = ("grd", "gen", "div", "pwm")
# These move on nearly every poll, so a change in them alone is not recorded
IGNORED_FIELDS = {
    *CONTEXT_FIELDS,
    "dat",
    "tim",
    "vol",
    "frq",
    "che",
    "rac",
    "rrac",
    *(f"ectp{number}" for number in range(1, 7)),
}


class ChangeHistory:
    """The latest changes of device values, kept in memory."""

    def __init__(self) -> None:
        """Start with an empty history."""
        self._changes: deque = deque(maxlen=HISTORY_SIZE)
        self._previous: dict = {}
        # Real serial -> mock serial
        self._aliases: dict = {}

    def aliases_for(self, devices: Iterable[BaseDevice]) -> dict[int, int]:
        """Return the mock serial of each real serial, numbering new devices.

        A serial keeps its number, also when its device goes away or another one
        appears, so earlier log lines and history stay true.
        """
        for serial in sorted(device.data["sno"] for device in devices):
            self._aliases.setdefault(serial, FIRST_MOCK_SERIAL + len(self._aliases))
        return self._aliases

    def record(self, devices: Iterable[BaseDevice]) -> None:
        """Compare each device with the previous poll and keep what changed.

        The first poll of a device only sets the values to compare with.
        """
        aliases = self.aliases_for(devices)
        for device in devices:
            serial = device.data["sno"]
            old = self._previous.get(serial)
            # A copy, so a later change of the same dict is still seen
            new = self._previous[serial] = dict(device.data)
            if old is None:
                continue
            # Field name -> [old, new]; None for a field that was not sent
            changed = {
                key: [old.get(key), new.get(key)]
                for key in {**old, **new}
                if key not in IGNORED_FIELDS and old.get(key) != new.get(key)
            }
            if not changed:
                continue
            power = {key: new[key] for key in CONTEXT_FIELDS if key in new}
            self._changes.append(
                {
                    "time": dt_util.now().isoformat(timespec="seconds"),
                    # The real serial: the mock one is chosen at download time
                    "serial": serial,
                    "kind": device.kind,
                    "changed": changed,
                    "power": power,
                }
            )
            _log_change(f"{device.kind} {aliases[serial]}", changed, power)

    def as_list(self) -> list[dict]:
        """Return the changes, oldest first, with mock serials."""
        return [
            {
                "time": change["time"],
                "device": f"{change['kind']} {self._aliases[change['serial']]}",
                "changed": change["changed"],
                "power": change["power"],
            }
            for change in self._changes
        ]


def _log_change(device: str, changed: dict, power: dict) -> None:
    """Write one change to the debug log, such as "zappi 90000001 changed: ..."."""
    line = ", ".join(f"{key} {old} -> {new}" for key, (old, new) in changed.items())
    if power:
        context = ", ".join(f"{key} {value}" for key, value in power.items())
        line = f"{line} ({context})"
    _LOGGER.debug("%s changed: %s", device, line)
