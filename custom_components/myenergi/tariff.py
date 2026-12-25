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

_LOGGER: logging.Logger = logging.getLogger(__package__)


TARIFF_DUAL = "dual"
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


def tariff_kind(row: dict) -> str:
    """Return 'dual', 'dynamic' or 'single' for a GetEnergyProviders row.

    isEconomy and isFlexible arrive as the text "True"/"False", not booleans.
    """
    if str(row.get("isEconomy")) == "True":
        return TARIFF_DUAL
    if str(row.get("isFlexible")) == "True":
        return TARIFF_DYNAMIC
    return TARIFF_SINGLE


def minutes_to_text(minutes: float | str) -> str:
    """1410 -> '23:30'. 1440 is shown as '24:00'."""
    return f"{int(minutes) // 60:02d}:{int(minutes) % 60:02d}"


def main_unit(price: float | None) -> float | None:
    """myenergi gives prices in pence or cents; return pounds, euros, ..."""
    return None if price is None else round(price / 100, 6)


def describe_schedules(schedules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A readable copy of the schedules, for entity attributes."""
    described = []
    for schedule in schedules:
        described.append(
            {
                "days": schedule.get("days"),
                "bands": [
                    {
                        "from": minutes_to_text(band.get("fromMinutes")),
                        "to": minutes_to_text(band.get("toMinutes")),
                        "price": main_unit(band.get("price")),
                    }
                    for band in sorted(
                        schedule.get("tariffs") or [],
                        key=lambda band: band.get("fromMinutes", 0),
                    )
                ],
            }
        )
    return described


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
