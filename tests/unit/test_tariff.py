"""Test the myenergi account tariff helpers.

These cover the pure conversion helpers, which need no Home
Assistant instance. The band and price shapes used here are the ones a real
account returned, including prices arriving as floats and ids as GUID strings.
"""

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest
from pymyenergi.tariff import Price

from custom_components.myenergi.tariff import join_periods
from custom_components.myenergi.tariff import pick_hub
from custom_components.myenergi.tariff import redact
from custom_components.myenergi.tariff import tariff_kind


def _price(start_hour: int, end_hour: int, value: float) -> Price:
    """A price from one hour to another on 27 December 2026."""
    day = datetime(2026, 12, 27, tzinfo=UTC)
    return Price(
        day + timedelta(hours=start_hour), day + timedelta(hours=end_hour), value
    )


def test_join_periods_joins_equal_prices_that_touch():
    """A period ends where the price changes, or where a price is missing."""
    prices = [_price(0, 1, 7), _price(1, 2, 7), _price(2, 3, 25), _price(4, 5, 25)]

    assert join_periods(prices) == [_price(0, 2, 7), _price(2, 3, 25), _price(4, 5, 25)]


@pytest.mark.parametrize(
    ("row", "schedules", "expected"),
    [
        ({"isEconomy": "True"}, [], "time_of_use"),
        ({"isFlexible": "True"}, [], "dynamic"),
        ({}, [{"tariffs": [{"price": 7}, {"price": 25}]}], "time_of_use"),
        ({}, [{"tariffs": [{"price": 7}]}], "single"),
        ({}, [], "single"),
    ],
)
def test_tariff_kind(row, schedules, expected):
    """The flags arrive as the text True/False; several prices mean time of use."""
    assert tariff_kind(row, schedules) == expected


def test_pick_hub_prefers_the_polled_serial():
    """With several hubs on an account, the one that is polled is chosen."""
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
