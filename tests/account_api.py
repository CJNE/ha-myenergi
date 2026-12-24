"""A fake myenergi account API, the one the myenergi app talks to.

The account API holds the tariff (supplier, tariff name, price schedule). It is
reached through the app login, not through the hub. `AccountApi` takes the
place of pymyenergi's `Connection.send` for those requests, so the
integration's own tariff code runs for real: it builds the requests, reads the
replies and refreshes after a save.

The data is what a customer would see: one hub, one location and
a short list of suppliers. Change `hub`, `locations`, `providers`, `schedules`
or `current_provider` before the entry is set up, or `save_reply`, `rejected_writes`
and `read_error` at any time.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs
from urllib.parse import urlsplit

from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import WrongCredentials

HUB_ID = "hub-1"
LOCATION_ID = 11
# A GET /api/Location reply read from an account, with the personal values replaced
LOCATION = json.loads(
    (Path(__file__).parent / "fixtures" / "location.json").read_text()
)["content"][0]
OCTOPUS_GO = {
    "energyProvider": "Octopus",
    "tariffName": "Intelligent Octopus Go",
    "guid": "guid-iog",
    "isEconomy": "True",
    "isFlexible": "False",
    "country": "GB",
}
STANDARD = {
    "energyProvider": "British Gas",
    "tariffName": "Standard Variable",
    "guid": "guid-std",
    "isEconomy": "False",
    "isFlexible": "True",
    "country": "GB",
}


class AccountApi:
    """The account API: replies to reads, and records what is written."""

    def __init__(self) -> None:
        """Start with one hub, one location and the Flexible tariff set."""
        self.hub = {
            "hubId": HUB_ID,
            "serialNo": "10000000",
            "hubName": "Test Hub",
            "locationId": LOCATION_ID,
            "hubPassword": "secret",
        }
        self.hubs = [self.hub]
        self.locations = [LOCATION]
        self.providers = [OCTOPUS_GO, STANDARD]
        self.current_provider = STANDARD
        self.schedules: list[dict] = []
        # Half-hour prices per day ("2026-12-23"), as for a dynamic tariff
        self.prices: dict[str, list[dict]] = {}
        # Raised by the half-hour price read only, when set
        self.price_error: Exception | None = None
        # Limits price_error to the read of this day
        self.price_error_day: str | None = None
        # The reply to a PUT or POST. {"status": 1} is what myenergi sends when it saves.
        self.save_reply: dict = {"status": 1}
        # How many of the next PUT or POST requests get a 401.
        self.rejected_writes = 0
        # Raised by every read except the location lookup when set, as when the
        # account API is down. (Setting up needs the location, so it still works.)
        self.read_error: Exception | None = None
        # The read whose path ends like this gets an error object instead of data
        self.error_reply_for: str | None = None
        self.writes: list[tuple[str, str, object]] = []
        self.countries_asked: list[str] = []
        self.requests: list[tuple[str, str]] = []
        # Stands in for the Cognito login service of the app. The class is what
        # pymyenergi calls to log in; the instance is what it logged in as.
        self.cognito = MagicMock()
        self.cognito_class = MagicMock(return_value=self.cognito)

    def reject_token_refresh(self, times: int) -> None:
        """Make the next `times` token refreshes at Cognito fail with a 401."""
        remaining = times

        def check_token() -> None:
            nonlocal remaining
            if remaining:
                remaining -= 1
                raise WrongCredentials("token refresh rejected")

        self.cognito.check_token.side_effect = check_token

    def _store(self, path: str, body) -> None:
        """Keep what a successful save wrote, so the next read shows it."""
        if path.endswith("/SaveDualTariffEnergyPrices"):
            self.schedules = body
        else:
            provider_id = body["energySetup"]["energyProviderId"]
            self.current_provider = next(
                row for row in self.providers if row["guid"] == provider_id
            )

    async def send(self, method: str, url: str, json=None, oauth=False):
        """Answer a request the way the account API does."""
        assert oauth, "only the account API is reached with the app login"
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        path = parts.path
        self.requests.append((method, path))

        # The real API answers 400 to an empty invitationId
        if query.get("invitationId") == [""]:
            raise MyenergiException(400)

        if method in ("PUT", "POST"):
            if self.rejected_writes:
                self.rejected_writes -= 1
                raise WrongCredentials("token rejected")
            self.writes.append((method, path, json))
            if self.save_reply.get("status") == 1:
                self._store(path, json)
            return self.save_reply

        if self.read_error and path != "/api/Location":
            raise self.read_error
        if self.error_reply_for and path.endswith(self.error_reply_for):
            return {"status": -1, "statustext": "something went wrong"}
        if path == "/api/AccountAccess/Hubs":
            return {"content": {"hubs": self.hubs}}
        if path == "/api/Location":
            return {"content": self.locations}
        if path.endswith("/GetEnergyProviders"):
            self.countries_asked.append(query["countryCode"][0])
            return {"content": self.providers}
        if path.endswith("/Hubs/EnergyProvider"):
            return {"content": self.current_provider}
        if path.endswith("/GetDualTariffEnergyPrices"):
            return {"content": self.schedules}
        if path.endswith("/GetBestPriceIntervalsGraph"):
            day = query["dateOfTariff"][0]
            if self.price_error and self.price_error_day in (None, day):
                raise self.price_error
            prices = self.prices.get(query["dateOfTariff"][0], [])
            return {"content": {"energyPrices": prices, "currency": "cent"}}
        raise AssertionError(f"The fake account API has no reply for {method} {url}")
