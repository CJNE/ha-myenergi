"""A fake myenergi account API, the one the myenergi app talks to.

The account API holds the tariff (supplier, tariff name, price schedule). It is
reached through the app login, not through the hub. `AccountApi` takes the
place of pymyenergi's `Connection.send` for those requests, so the
integration's own tariff code runs for real: it builds the requests and reads
the replies.

The data is what a customer would see: one hub and one location. Change `hub`,
`locations`, `schedules` or `current_provider` before the entry is set up, or
`read_error` at any time.
"""

import json
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs
from urllib.parse import urlsplit

from pymyenergi.exceptions import MyenergiException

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


def half_hour_prices(day: date, first: float) -> list[dict]:
    """48 prices for a day: the first half hour costs `first`, each next one 0.001 more."""
    midnight = datetime.combine(day, time())
    return [
        {
            "validFrom": (midnight + timedelta(minutes=30 * slot)).isoformat(),
            "validTo": (midnight + timedelta(minutes=30 * slot + 30)).isoformat(),
            "valueWithVAT": round(first + slot / 1000, 3),
            "valueWithoutVAT": round(first + slot / 1000, 3),
        }
        for slot in range(48)
    ]


class AccountApi:
    """The account API: replies to reads."""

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
        self.current_provider = STANDARD
        self.schedules: list[dict] = []
        # Half-hour prices per day ("2026-12-23"), as for a dynamic tariff
        self.prices: dict[str, list[dict]] = {}
        # Raised by the half-hour price read only, when set
        self.price_error: Exception | None = None
        # Limits price_error to the read of this day
        self.price_error_day: str | None = None
        # Raised by every read except the location lookup when set, as when the
        # account API is down. (Setting up needs the location, so it still works.)
        self.read_error: Exception | None = None
        # The read whose path ends like this gets an error object instead of data
        self.error_reply_for: str | None = None
        self.requests: list[tuple[str, str]] = []
        # The hubs that the requests were about
        self.hub_ids: set[str] = set()
        # Stands in for the Cognito login service of the app. The class is what
        # pymyenergi calls to log in; the instance is what it logged in as.
        self.cognito = MagicMock()
        self.cognito_class = MagicMock(return_value=self.cognito)

    async def send(self, method: str, url: str, json=None, oauth=False):
        """Answer a request the way the account API does."""
        assert oauth, "only the account API is reached with the app login"
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        path = parts.path
        self.requests.append((method, path))
        self.hub_ids.update(query.get("hubId", []))

        # The real API answers 400 to an empty invitationId
        if query.get("invitationId") == [""]:
            raise MyenergiException(400)

        assert method == "GET", "the integration only reads the account"

        if self.read_error and path != "/api/Location":
            raise self.read_error
        if self.error_reply_for and path.endswith(self.error_reply_for):
            return {"status": -1, "statustext": "something went wrong"}
        if path == "/api/AccountAccess/Hubs":
            return {"content": {"hubs": self.hubs}}
        if path == "/api/Location":
            return {"content": self.locations}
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
        if path == "/api/AccountAccess/LibbiMode":
            return {"content": {query["serialNo"][0]: True}}
        if path.endswith("/LibbiChargeSetup"):
            return {"content": {"energyTarget": 12880}}
        raise AssertionError(f"The fake account API has no reply for {method} {url}")
