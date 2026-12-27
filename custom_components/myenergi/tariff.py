"""myenergi account tariff support.

Reads the electricity tariff of a myenergi account: the supplier/tariff choice
and the half-hourly import price schedule. This is the data behind the official
app's "Set Up Your Tariff" screen.

These calls go to the account API at ``myaccount.myenergi.com``, not to the
director/hub API used for device polling. Authentication is reused from
pymyenergi's ``Connection``, which already signs in to the myenergi Cognito
user pool when app credentials (``app_email`` / ``app_password``) are set, and
which appends the guest ``invitationId`` to OAuth URLs by itself.

The price calculations (current, next, lowest, highest and average) are here too,
without Home Assistant.
"""

import logging
from collections.abc import Callable
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from typing import Any

from pymyenergi.tariff import Price

_LOGGER: logging.Logger = logging.getLogger(__package__)


TARIFF_TIME_OF_USE = "time_of_use"
TARIFF_DYNAMIC = "dynamic"
TARIFF_SINGLE = "single"

# Days of prices read around today, so that a period has its real start and end
DAYS_BEFORE = 7
DAYS_AFTER = 8
# A period this long never changes price: every schedule repeats each week
NEVER_CHANGES = timedelta(days=8)

# Gives the half-hour prices of a day
type PricesOfDay = Callable[[date], list[Price]]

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


def _start_of_day(now: datetime, days_later: int = 0) -> datetime:
    """Return midnight of today, or of a later day, in the time zone of now."""
    day = now.date() + timedelta(days=days_later)
    return datetime.combine(day, time(), now.tzinfo)


def _periods(prices_of: PricesOfDay, now: datetime) -> list[Price]:
    """Return the price periods around today."""
    return join_periods(
        [
            price
            for offset in range(-DAYS_BEFORE, DAYS_AFTER + 1)
            for price in prices_of(now.date() + timedelta(days=offset))
        ]
    )


def _periods_today(prices_of: PricesOfDay, now: datetime) -> list[Price]:
    """Return the price periods of which any part is today."""
    start = _start_of_day(now)
    end = _start_of_day(now, days_later=1)
    return [p for p in _periods(prices_of, now) if p.start < end and p.end > start]


def _current_or_next(periods: list[Price], now: datetime) -> Price | None:
    """Return the first period that has not ended, else the last one of the day."""
    if not periods:
        return None
    return next((p for p in periods if p.end > now), periods[-1])


def current_price(prices_of: PricesOfDay, now: datetime) -> Price | None:
    """Return the price period of now."""
    periods = _periods(prices_of, now)
    return next((p for p in periods if p.start <= now < p.end), None)


def next_price(prices_of: PricesOfDay, now: datetime) -> Price | None:
    """Return the first price period that has not started yet."""
    return next((p for p in _periods(prices_of, now) if p.start > now), None)


def lowest_price(prices_of: PricesOfDay, now: datetime) -> Price | None:
    """Return today's cheapest price period."""
    periods = _periods_today(prices_of, now)
    lowest = min((p.value for p in periods), default=None)
    return _current_or_next([p for p in periods if p.value == lowest], now)


def highest_price(prices_of: PricesOfDay, now: datetime) -> Price | None:
    """Return today's most expensive price period."""
    periods = _periods_today(prices_of, now)
    highest = max((p.value for p in periods), default=None)
    return _current_or_next([p for p in periods if p.value == highest], now)


def average_price(prices_of: PricesOfDay, now: datetime) -> Price | None:
    """Return the average of today's half hours, as a price that lasts all day."""
    prices = prices_of(now.date())
    if not prices:
        return None
    average = sum(price.value for price in prices) / len(prices)
    return Price(_start_of_day(now), _start_of_day(now, days_later=1), average)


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
