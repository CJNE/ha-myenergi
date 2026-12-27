"""myenergi account tariff support.

Reads the electricity tariff of a myenergi account: the supplier/tariff choice
and the half-hourly import price schedule. This is the data behind the official
app's "Set Up Your Tariff" screen.

These calls go to the account API at ``myaccount.myenergi.com``, not to the
director/hub API used for device polling. Authentication is reused from
pymyenergi's ``Connection``, which already signs in to the myenergi Cognito
user pool when app credentials (``app_email`` / ``app_password``) are set, and
which appends the guest ``invitationId`` to OAuth URLs by itself.
"""

import logging
from typing import Any

from pymyenergi.tariff import Price

_LOGGER: logging.Logger = logging.getLogger(__package__)


TARIFF_TIME_OF_USE = "time_of_use"
TARIFF_DYNAMIC = "dynamic"
TARIFF_SINGLE = "single"

# Keys never written to the log, to an attribute or to diagnostics.
# hubPassword is a hub secret; the rest is the account holder's address.
REDACT_KEYS = frozenset(
    {
        "hubPassword",
        "password",
        "token",
        "accessToken",
        "refreshToken",
        "address1",
        "address2",
        "address3",
        "town",
        "county",
        "postCode",
        "postalCode",
        "latitude",
        "longitude",
        # The hubs reply carries the account owner's identity and the names on
        # each invitation.
        "owner",
        "ownerEmail",
        "ownerName",
        "email",
        "userName",
        "firstName",
        "lastName",
        # These identify the install; the hub serial is also the login name.
        # hubId stays: an internal id that helps to tell hubs apart in a log.
        "serialNo",
        "hubName",
        "locationId",
        "invitationId",
    }
)


def redact(value: Any) -> Any:
    """Copy a reply with secret and address values replaced, for logging."""
    if isinstance(value, dict):
        return {
            key: ("**redacted**" if key in REDACT_KEYS else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def tariff_kind(row: dict, schedules: list[dict[str, Any]]) -> str:
    """Return 'single', 'time_of_use' or 'dynamic' for the tariff of an account.

    isEconomy and isFlexible arrive as the text "True"/"False", not booleans.
    """
    if str(row.get("isFlexible")) == "True":
        return TARIFF_DYNAMIC
    prices = {
        band.get("price")
        for schedule in schedules
        for band in schedule.get("tariffs") or []
    }
    if str(row.get("isEconomy")) == "True" or len(prices) > 1:
        return TARIFF_TIME_OF_USE
    return TARIFF_SINGLE


def main_unit(price: float | None) -> float | None:
    """myenergi gives prices in pence or cents; return pounds, euros, ..."""
    return None if price is None else round(price / 100, 6)


def join_periods(prices: list[Price]) -> list[Price]:
    """Join half hours that touch and have the same price into one period."""
    periods: list[Price] = []
    for price in prices:
        last = periods[-1] if periods else None
        if last and last.end == price.start and last.value == price.value:
            periods[-1] = Price(last.start, price.end, last.value)
        else:
            periods.append(price)
    return periods


def pick_hub(
    hubs: list[dict[str, Any]], serial_number: int | str | None
) -> dict[str, Any] | None:
    """The hub matching the polled serial number, else the first hub."""
    if not hubs:
        return None
    if serial_number is not None:
        wanted = str(serial_number)
        for hub in hubs:
            if str(hub.get("serialNo")) == wanted:
                return hub
    return hubs[0]
