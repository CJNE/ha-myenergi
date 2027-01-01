"""A fake myenergi hub, the part of the cloud that is reached with the API key.

`HubApi` answers the web requests of pymyenergi, so the library's own code runs
in the tests: it checks the replies, names the devices and adds up the energy.
Requests with the app login are not answered here, see account_api.py.
"""

import copy
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

from pymyenergi.connection import Connection

FIXTURES = Path(__file__).parent / "fixtures"
STATUS = "/cgi-jstatus-*"
NAMES = "/cgi-get-app-key-"
HISTORY = "/cgi-jdayhour-"
# The hub accepts these commands. The site only changes when a test changes it.
COMMANDS = ("/cgi-zappi-", "/cgi-eddi-", "/cgi-libbi-", "/cgi-set-", "/cgi-batt-")
JOULES = 3_600_000  # in one kWh; the hub counts energy in joules
# The first letter of a device in a request, and its recorded day of energy
HISTORY_FILES = {"Z": "history_zappi", "E": "history_eddi", "L": "history_libbi"}


class HubApi:
    """The hub: its devices, their names and the energy of today."""

    def __init__(self, site: dict) -> None:
        """Start with a recorded site; a test may change it at any time."""
        self.site = site
        # Rows of joules per kind of device, Z, E or L. None gives a reply without
        # rows; an exception is raised.
        self.history: dict[str, list[dict] | Exception | None] = {
            kind: json.loads((FIXTURES / f"{name}.json").read_text())
            for kind, name in HISTORY_FILES.items()
        }
        self.requests: list[str] = []

    def answer(self, url: str) -> Any:
        """Return what the hub sends for a request."""
        self.requests.append(url)
        if url == STATUS:
            return copy.deepcopy(self.site["devices"])
        if url == NAMES:
            return copy.deepcopy(self.site["keys"])
        if url.startswith(HISTORY):
            device = url.removeprefix(HISTORY).split("-")[0]
            rows = self.history[device[0]]
            if isinstance(rows, Exception):
                raise rows
            return {f"U{device[1:]}": rows}
        if url.startswith(COMMANDS):
            return {"status": 0, "cpm": 0}
        raise AssertionError(f"The fake hub has no reply for {url}")


@contextmanager
def fake_hub(site: dict) -> Iterator[HubApi]:
    """Let a fake hub with this site answer the requests made with the API key."""
    hub = HubApi(site)
    with_app_login = Connection.get

    async def get(
        connection: Connection, url: str, data: Any = None, oauth: bool = False
    ) -> Any:
        if oauth:
            return await with_app_login(connection, url, data, oauth)
        return hub.answer(url)

    with patch("pymyenergi.connection.Connection.get", new=get):
        yield hub
