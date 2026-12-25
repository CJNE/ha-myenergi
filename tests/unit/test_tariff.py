"""Test the myenergi account tariff helpers.

These cover the pure conversion helpers, which need no Home
Assistant instance. The band and price shapes used here are the ones a real
account returned, including prices arriving as floats and ids as GUID strings.
"""

import datetime

import pytest

from custom_components.myenergi.tariff import band_at
from custom_components.myenergi.tariff import describe_schedules
from custom_components.myenergi.tariff import minutes_to_text
from custom_components.myenergi.tariff import myenergi_weekday
from custom_components.myenergi.tariff import pick_hub
from custom_components.myenergi.tariff import price_at
from custom_components.myenergi.tariff import redact
from custom_components.myenergi.tariff import tariff_kind

# A dual rate day as the account API returns it: prices as floats, ids as GUIDs.
REAL_BANDS = [
    {
        "id": "27b329ce-f4e0-11f1-aee8-ab0d57147356",
        "fromMinutes": 0,
        "toMinutes": 330,
        "price": 7.0,
    },
    {
        "id": "27b33f40-f4e0-11f1-aee8-ab0d57147356",
        "fromMinutes": 330,
        "toMinutes": 1410,
        "price": 27.0,
    },
    {
        "id": "27b335d6-f4e0-11f1-aee8-ab0d57147356",
        "fromMinutes": 1410,
        "toMinutes": 1440,
        "price": 7.0,
    },
]
REAL_SCHEDULES = [
    {
        "days": [1, 2, 3, 4, 5, 6, 0],
        "energySetupId": "51e0a65a-4d97-ed11-abd8-06f176cdd90c",
        "tariffs": REAL_BANDS,
    }
]


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"isEconomy": "True", "isFlexible": "False"}, "dual"),
        ({"isEconomy": "False", "isFlexible": "True"}, "dynamic"),
        ({"isEconomy": "False", "isFlexible": "False"}, "single"),
        ({}, "single"),
    ],
)
def test_tariff_kind_reads_text_booleans(row, expected):
    """isEconomy and isFlexible arrive as the text True/False, not booleans."""
    assert tariff_kind(row) == expected


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        (datetime.date(2026, 12, 13), 0),  # Sunday
        (datetime.date(2026, 12, 14), 1),  # Monday
        (datetime.date(2026, 12, 10), 4),  # Thursday
        (datetime.date(2026, 12, 12), 6),  # Saturday
    ],
)
def test_myenergi_weekday_puts_sunday_at_zero(date, expected):
    """Python counts from Monday, myenergi from Sunday."""
    assert myenergi_weekday(date.weekday()) == expected


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [(0, 0, 7.0), (5, 29, 7.0), (5, 30, 27.0), (23, 29, 27.0), (23, 30, 7.0)],
)
def test_band_at_finds_the_price_in_force(hour, minute, expected):
    when = datetime.datetime(2026, 12, 10, hour, minute)
    assert band_at(REAL_SCHEDULES, when)["price"] == expected


def test_band_at_returns_none_when_the_day_is_not_covered():
    monday_only = [{"days": [1], "tariffs": REAL_BANDS}]
    sunday = datetime.datetime(2026, 12, 13, 2, 0)
    assert band_at(monday_only, sunday) is None
    assert band_at([], sunday) is None


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [(0, "00:00"), (330, "05:30"), (1410, "23:30"), (1440, "24:00")],
)
def test_minutes_to_text(minutes, expected):
    assert minutes_to_text(minutes) == expected


def test_describe_schedules_is_readable():
    described = describe_schedules(REAL_SCHEDULES)
    assert described[0]["bands"][0] == {"from": "00:00", "to": "05:30", "price": 0.07}
    assert described[0]["days"] == [1, 2, 3, 4, 5, 6, 0]


def test_pick_hub_prefers_the_polled_serial():
    hubs = [{"serialNo": "111", "hubId": "a"}, {"serialNo": "24047041", "hubId": "b"}]
    assert pick_hub(hubs, 24047041)["hubId"] == "b"
    assert pick_hub(hubs, 999)["hubId"] == "a"
    assert pick_hub([], 1) is None


def test_redact_masks_secrets_and_personal_data():
    """Nothing secret or personal may reach a log or diagnostics."""
    reply = {
        "hubs": [
            {
                "hubId": "a",
                "hubPassword": "secret",
                "ownerEmail": "someone@example.com",
                "invitationDetails": {"firstName": "Someone", "appAccess": True},
            }
        ],
        "address": {"id": 1, "address1": "1 The Street", "postCode": "AB1 2CD"},
    }
    out = redact(reply)
    assert out["hubs"][0]["hubPassword"] == "**redacted**"
    assert out["hubs"][0]["ownerEmail"] == "**redacted**"
    assert out["hubs"][0]["invitationDetails"]["firstName"] == "**redacted**"
    assert out["address"]["address1"] == "**redacted**"
    assert out["address"]["postCode"] == "**redacted**"
    # Values that are not secret are left alone.
    assert out["hubs"][0]["hubId"] == "a"
    assert out["address"]["id"] == 1
    assert out["hubs"][0]["invitationDetails"]["appAccess"] is True


def test_band_at_returns_none_when_no_band_covers_the_time():
    """A schedule with a gap has no price in the gap."""
    morning_only = [{"days": [4], "tariffs": REAL_BANDS[:1]}]

    assert band_at(morning_only, datetime.datetime(2026, 12, 10, 12, 0)) is None


@pytest.mark.parametrize(
    "interval",
    [{}, {"validFrom": None}, {"validFrom": "nonsense"}],
)
def test_price_at_skips_an_interval_without_a_usable_time(interval):
    """One unusable row does not hide the price of the next one."""
    now = datetime.datetime(2026, 12, 10, 12, 10)
    good = {"validFrom": "2026-12-10T12:00:00", "valueWithVAT": 7.0}

    assert price_at([interval, good], now)[1] == 7.0


def test_redact_masks_what_identifies_the_install():
    """Users paste logs into public issues; the hub serial is the login name."""
    hub = {
        "hubId": "h-1",
        "serialNo": "10000000",
        "hubName": "My hub",
        "locationId": "l-1",
        "invitationId": "i-1",
        "countryCode": "NL",
    }
    out = redact({"hub": hub})

    assert out["hub"] == {
        **dict.fromkeys(hub, "**redacted**"),
        "hubId": "h-1",
        "countryCode": "NL",
    }
