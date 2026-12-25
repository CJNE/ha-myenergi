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
from datetime import datetime
from datetime import timedelta

_LOGGER: logging.Logger = logging.getLogger(__package__)


SLOTS_PER_DAY = 48
SLOT_MINUTES = 30
MINUTES_PER_DAY = SLOTS_PER_DAY * SLOT_MINUTES
PRICE_MIN = 1
PRICE_MAX = 99

# myenergi day numbers, Monday first. 0 is Sunday.
ALL_DAYS = [1, 2, 3, 4, 5, 6, 0]

# Named rather than written inline as `except (KeyError, TypeError):` because
# Ruff's formatter targets py314 and strips the now-optional parentheses
# (PEP 758). That is a SyntaxError on the Python 3.13 that the minimum supported
# Home Assistant runs on.
MALFORMED_BAND_ERRORS = (KeyError, TypeError)
BAD_INTERVAL_ERRORS = (KeyError, TypeError, ValueError)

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


class TariffApiError(Exception):
    """Raised when the tariff cannot be saved without losing settings."""


def redact(value):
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


def myenergi_weekday(python_weekday: int) -> int:
    """Convert date.weekday() (0 = Monday) to a myenergi day (0 = Sunday)."""
    return (python_weekday + 1) % 7


def bands_to_slots(bands: list) -> dict:
    """Server bands -> {price: sorted half-hour slot numbers 0..47}."""
    out: dict = {}
    for band in bands:
        slots = out.setdefault(band["price"], [])
        for minute in range(0, MINUTES_PER_DAY, SLOT_MINUTES):
            if band["fromMinutes"] <= minute < band["toMinutes"]:
                slots.append(minute // SLOT_MINUTES)
    return {price: sorted(set(slots)) for price, slots in out.items()}


def slots_to_bands(prices: dict) -> list:
    """{price: slot numbers} -> bands, grouped by price as the app sends them."""
    bands = []
    for price, slots in prices.items():
        run_start = previous = None
        for slot in sorted(set(slots)) + [None]:
            if run_start is None:
                run_start = previous = slot
            elif slot is not None and slot == previous + 1:
                previous = slot
            else:
                bands.append(
                    {
                        "fromMinutes": run_start * SLOT_MINUTES,
                        "toMinutes": previous * SLOT_MINUTES + SLOT_MINUTES,
                        "price": price,
                    }
                )
                run_start = previous = slot
    return bands


def schedule_for_day(schedules: list, day: int):
    """The schedule covering a myenergi day number, or None."""
    for schedule in schedules:
        if day in (schedule.get("days") or []):
            return schedule
    return None


def band_at(schedules: list, when):
    """The price band in effect at local datetime `when`, or None.

    `when` must be local wall-clock time for the location: the schedule carries
    no timezone.
    """
    schedule = schedule_for_day(schedules, myenergi_weekday(when.weekday()))
    if schedule is None:
        return None
    minute = when.hour * 60 + when.minute
    for band in schedule.get("tariffs") or []:
        if band.get("fromMinutes") <= minute < band.get("toMinutes"):
            return band
    return None


def price_at(intervals: list, when):
    """The half-hour price at local datetime `when`, or None.

    Returns (start, price). Like the schedule, the price list carries no
    timezone, so it is compared as local wall-clock time.
    """
    now = when.replace(tzinfo=None)
    for interval in intervals:
        try:
            start = datetime.fromisoformat(interval["validFrom"]).replace(tzinfo=None)
        except BAD_INTERVAL_ERRORS:
            continue
        if start <= now < start + timedelta(minutes=SLOT_MINUTES):
            return start, interval.get("valueWithVAT")
    return None


def minutes_to_text(minutes) -> str:
    """1410 -> '23:30'. 1440 is shown as '24:00'."""
    return f"{int(minutes) // 60:02d}:{int(minutes) % 60:02d}"


def describe_schedules(schedules: list) -> list:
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
                        "price": band.get("price"),
                    }
                    for band in sorted(
                        schedule.get("tariffs") or [],
                        key=lambda band: band.get("fromMinutes", 0),
                    )
                ],
            }
        )
    return described


def round_trip_matches(bands: list) -> bool:
    """True if bands -> slots -> bands describes the same day.

    A read-only check that the conversion helpers agree with what the server
    sent, before any of this is used to write a schedule back.
    """
    try:
        rebuilt = slots_to_bands(bands_to_slots(bands))
    except MALFORMED_BAND_ERRORS:
        return False

    def as_slot_prices(band_list):
        mapping = {}
        for band in band_list:
            for minute in range(
                int(band["fromMinutes"]), int(band["toMinutes"]), SLOT_MINUTES
            ):
                mapping[minute // SLOT_MINUTES] = band["price"]
        return mapping

    try:
        return as_slot_prices(bands) == as_slot_prices(rebuilt)
    except MALFORMED_BAND_ERRORS:
        return False


def pick_hub(hubs: list, serial_number):
    """The hub matching the polled serial number, else the first hub."""
    if not hubs:
        return None
    if serial_number is not None:
        wanted = str(serial_number)
        for hub in hubs:
            if str(hub.get("serialNo")) == wanted:
                return hub
    return hubs[0]


def safe_hub(hub: dict) -> dict:
    """Only the hub fields needed downstream. Drops hubPassword."""
    return {
        "hubId": hub.get("hubId"),
        "serialNo": hub.get("serialNo"),
        "hubName": hub.get("hubName"),
        "locationId": hub.get("locationId"),
        "invitationId": hub.get("invitationId"),
        "countryCode": hub.get("locationCountryCode") or "GB",
    }


def parse_minutes(value) -> int:
    """'HH:MM' (or a number of minutes) -> minutes from midnight.

    '24:00' is accepted as the end of the day. Half-hour steps only, matching
    the 48 slots the app works in.
    """
    if value is None or isinstance(value, bool):
        raise ValueError(f"{value!r} is not a time like '05:30'")
    if isinstance(value, (int, float)):
        minutes = int(value)
    else:
        parts = str(value).strip().split(":")
        if len(parts) not in (2, 3) or not all(part.isdigit() for part in parts):
            raise ValueError(f"{value!r} is not a time like '05:30'")
        if len(parts) == 3 and int(parts[2]):
            raise ValueError(f"{value!r} must not have seconds")
        minutes = int(parts[0]) * 60 + int(parts[1])
    if minutes % SLOT_MINUTES:
        raise ValueError(
            f"{value!r} is not on a half hour; the tariff works in 30 minute slots"
        )
    if not 0 <= minutes <= MINUTES_PER_DAY:
        raise ValueError(f"{value!r} is outside 00:00-24:00")
    return minutes


def validate_schedules(schedules: list) -> None:
    """Raise ValueError unless the schedules obey the rules the app enforces.

    The server's own checks are unknown, so these mirror the app: every half
    hour of a day belongs to exactly one price, a weekday appears in at most one
    schedule, and prices are whole pence from 1 to 99.
    """
    if not schedules:
        raise ValueError("at least one schedule is needed")

    seen_days: set = set()
    for schedule in schedules:
        days = schedule.get("days") or []
        if not days:
            raise ValueError("every schedule needs at least one day")
        for day in days:
            if day not in range(7):
                raise ValueError(f"day {day} is not 0-6, where 0 is Sunday")
            if day in seen_days:
                raise ValueError(
                    f"day {day} is in more than one schedule; a weekday may only "
                    "belong to one"
                )
            seen_days.add(day)

        bands = schedule.get("tariffs") or []
        if not bands:
            raise ValueError("every schedule needs at least one price band")

        covered = [0] * SLOTS_PER_DAY
        for band in bands:
            start = band["fromMinutes"]
            end = band["toMinutes"]
            price = band["price"]
            if start % SLOT_MINUTES or end % SLOT_MINUTES:
                raise ValueError(
                    f"band {minutes_to_text(start)}-{minutes_to_text(end)} is not "
                    "on half-hour steps"
                )
            if not 0 <= start < end <= MINUTES_PER_DAY:
                raise ValueError(
                    f"band {minutes_to_text(start)}-{minutes_to_text(end)} is not "
                    "inside a single day"
                )
            if float(price) != int(float(price)):
                raise ValueError(f"price {price} is not a whole number of pence")
            if not PRICE_MIN <= int(float(price)) <= PRICE_MAX:
                raise ValueError(
                    f"price {price} is outside {PRICE_MIN}-{PRICE_MAX} p/kWh"
                )
            for slot in range(int(start) // SLOT_MINUTES, int(end) // SLOT_MINUTES):
                covered[slot] += 1

        gaps = [slot for slot, count in enumerate(covered) if count == 0]
        overlaps = [slot for slot, count in enumerate(covered) if count > 1]
        if gaps or overlaps:
            detail = []
            if gaps:
                detail.append(
                    "no price for "
                    + ", ".join(minutes_to_text(s * SLOT_MINUTES) for s in gaps)
                )
            if overlaps:
                detail.append(
                    "more than one price for "
                    + ", ".join(minutes_to_text(s * SLOT_MINUTES) for s in overlaps)
                )
            raise ValueError(
                "every half hour of the day needs exactly one price: "
                + "; ".join(detail)
            )

    if len(schedules) == 1:
        prices = {float(band["price"]) for band in schedules[0]["tariffs"]}
        if len(prices) == 1:
            raise ValueError(
                "a single schedule with only one price is refused by the myenergi "
                "app, because it leaves nothing to optimise"
            )


def build_schedules(raw_schedules, energy_setup_id) -> list:
    """Turn a service call's schedules into the shape the API wants.

    Accepts bands as {from, to, price} with 'HH:MM' times, or the API's own
    {fromMinutes, toMinutes, price}. Validates, then normalises: prices become
    whole numbers and bands of equal price are merged and grouped together in
    ascending slot order, the way the app sends them.
    """
    if isinstance(raw_schedules, dict):
        raw_schedules = [raw_schedules]
    if not isinstance(raw_schedules, (list, tuple)) or not raw_schedules:
        raise ValueError("schedules must be a non-empty list of schedules")

    built = []
    for raw in raw_schedules:
        if not isinstance(raw, dict):
            raise TypeError("each schedule must have 'days' and 'bands'")

        days = raw.get("days")
        if days is None:
            raise ValueError("each schedule needs 'days' (0 is Sunday)")
        if not isinstance(days, (list, tuple)):
            days = [days]
        try:
            days = [int(day) for day in days]
        except (TypeError, ValueError) as err:
            raise ValueError(
                f"'days' must be whole numbers 0-6: {raw.get('days')!r}"
            ) from err

        raw_bands = raw.get("bands")
        if raw_bands is None:
            raw_bands = raw.get("tariffs")
        if not isinstance(raw_bands, (list, tuple)) or not raw_bands:
            raise ValueError("each schedule needs a non-empty 'bands' list")

        bands = []
        for band in raw_bands:
            if not isinstance(band, dict):
                raise TypeError("each band must have 'from', 'to' and 'price'")
            if "from" in band or "to" in band:
                start = parse_minutes(band.get("from"))
                end = parse_minutes(band.get("to"))
            else:
                start = parse_minutes(band.get("fromMinutes"))
                end = parse_minutes(band.get("toMinutes"))
            price = band.get("price")
            if price is None:
                raise ValueError("each band needs a 'price' in whole pence")
            try:
                price = float(price)
            except (TypeError, ValueError) as err:
                raise ValueError(
                    f"price {band.get('price')!r} is not a number"
                ) from err
            bands.append({"fromMinutes": start, "toMinutes": end, "price": price})

        built.append({"days": days, "energySetupId": energy_setup_id, "tariffs": bands})

    validate_schedules(built)

    for schedule in built:
        schedule["tariffs"] = [
            {
                "fromMinutes": int(band["fromMinutes"]),
                "toMinutes": int(band["toMinutes"]),
                "price": int(float(band["price"])),
            }
            for band in slots_to_bands(bands_to_slots(schedule["tariffs"]))
        ]
    # Normalising must not have changed what the day costs.
    validate_schedules(built)
    return built


# Settings of the home that live next to the tariff. A save replaces them all, so
# they are sent back as stored.
HOME_SETTINGS = (
    "airSourceHeatPump",
    "groundSourceHeatPump",
    "electricStorageHeating",
    "solarPanels",
    "windTurbine",
    "hydroelectric",
    "otherElectricHeating",
    "otherGeneration",
    "tariffExpirationDate",
)


def energy_setup_body(row: dict, stored: dict) -> dict:
    """The energySetup object for PUT /Location.

    The fields are the ones the myenergi website sends: the supplier and tariff
    from a GetEnergyProviders row, and the home settings as they are stored.
    Refuses rather than guess a setting that is not in the stored reply.
    """
    missing = [key for key in HOME_SETTINGS if key not in stored]
    if missing:
        raise TariffApiError(
            "Not saving the tariff, because myenergi did not return these home "
            f"settings and saving would reset them: {', '.join(missing)}"
        )
    body = {
        "id": stored["id"],
        "energyProvider": row["energyProvider"],
        "energyTariff": row["tariffName"],
        "energyProviderId": row["guid"],
        "isEconomy": str(row.get("isEconomy")) == "True",
        **{key: stored[key] for key in HOME_SETTINGS},
    }
    if stored.get("maxPowerOutput"):
        body["maxPowerOutput"] = stored["maxPowerOutput"]
    return body


def location_update(location: dict, row: dict) -> tuple[dict, dict]:
    """The address and energySetup that save a tariff on a location."""
    stored = location.get("energySetup") or {}
    if not stored.get("id"):
        raise TariffApiError(
            "This myenergi location has no energySetup id, so its tariff "
            "cannot be set from here"
        )
    address = location.get("address") or {}
    if not address.get("id"):
        raise TariffApiError("This myenergi location has no address id")
    return dict(address), energy_setup_body(row, stored)


def _normalise(value) -> str:
    return str(value or "").strip().casefold()


def find_provider_row(providers: list, supplier, tariff):
    """The provider row for a supplier and tariff, or None.

    Matches tariffName or the display name, ignoring case and spacing. Where a
    supplier has same-named duplicates the last wins, as the app does.
    """
    wanted_supplier = _normalise(supplier)
    wanted_tariff = _normalise(tariff)
    match = None
    for row in providers:
        if _normalise(row.get("energyProvider")) != wanted_supplier:
            continue
        names = {
            _normalise(row.get("tariffName")),
            _normalise(row.get("tariffFriendlyName")),
        }
        if wanted_tariff in names:
            match = row
    return match


def describe_choices(providers: list, supplier=None) -> str:
    """A short list of valid choices, for an error message."""
    wanted = _normalise(supplier)
    if wanted and any(_normalise(r.get("energyProvider")) == wanted for r in providers):
        tariffs = sorted(
            {
                str(row.get("tariffName"))
                for row in providers
                if _normalise(row.get("energyProvider")) == wanted
            }
        )
        return f"tariffs for {supplier}: " + ", ".join(tariffs)
    suppliers = sorted({str(row.get("energyProvider")) for row in providers})
    return "suppliers: " + ", ".join(suppliers)


def missing_days(schedules: list) -> list:
    """Weekdays that no schedule covers, as myenergi day numbers.

    Saving replaces the whole stored schedule, so any day left out ends up with
    no prices at all. The app always sends a full week; this is how a caller
    finds out it is about to do otherwise.
    """
    covered = {day for schedule in schedules for day in (schedule.get("days") or [])}
    return [day for day in range(7) if day not in covered]


def save_succeeded(reply) -> bool:
    """Whether a save reply counts as success.

    The app checks a 'status' field after saving prices and treats a falsy value
    as failure. A reply without the field is taken as success.
    """
    if not isinstance(reply, dict):
        return False
    if "status" not in reply:
        return True
    status = reply["status"]
    if isinstance(status, str):
        return status.strip().casefold() not in ("", "0", "false", "none", "null")
    return bool(status)
