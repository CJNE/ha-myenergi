"""Record which device values change, to learn what the myenergi values mean."""

import logging
from collections import deque

import homeassistant.util.dt as dt_util

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Users post diagnostics and logs in public issues. Device serial numbers identify
# an install, and the hub serial is the myenergi login name, so each device is
# shown with a mock serial instead: 90000001, 90000002, ... in order of the real
# serials.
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


def mock_serials(devices) -> dict:
    """Return the mock serial to show for each real serial."""
    serials = sorted(device.data["sno"] for device in devices)
    return {serial: FIRST_MOCK_SERIAL + index for index, serial in enumerate(serials)}


class ChangeHistory:
    """The latest changes of device values, kept in memory."""

    def __init__(self) -> None:
        """Start with an empty history."""
        self._changes: deque = deque(maxlen=HISTORY_SIZE)
        self._previous: dict = {}

    def record(self, devices) -> None:
        """Compare each device with the previous poll and keep what changed."""
        aliases = mock_serials(devices)
        for device in devices:
            serial = device.data["sno"]
            new = dict(device.data)
            old = self._previous.get(serial)
            self._previous[serial] = new
            if old is None:
                continue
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
                    "serial": serial,
                    "kind": device.kind,
                    "changed": changed,
                    "power": power,
                }
            )
            _LOGGER.debug(
                "%s %s changed: %s (%s)",
                device.kind,
                aliases[serial],
                ", ".join(
                    f"{key} {was} -> {now}" for key, (was, now) in changed.items()
                ),
                ", ".join(f"{key} {value}" for key, value in power.items()),
            )

    def as_list(self, aliases: dict) -> list[dict]:
        """Return the changes, oldest first, with mock serials."""
        return [
            {
                "time": change["time"],
                "device": f"{change['kind']} {aliases[change['serial']]}",
                "changed": change["changed"],
                "power": change["power"],
            }
            for change in self._changes
            # A device that is gone has no mock serial any more
            if change["serial"] in aliases
        ]
