"""Test the myenergi account tariff helpers.

These cover the pure conversion and validation helpers, which need no Home
Assistant instance. The band and price shapes used here are the ones a real
account returned, including prices arriving as floats and ids as GUID strings.
"""

import datetime

import pytest

from custom_components.myenergi.tariff import HOME_SETTINGS
from custom_components.myenergi.tariff import TariffApiError
from custom_components.myenergi.tariff import band_at
from custom_components.myenergi.tariff import bands_to_slots
from custom_components.myenergi.tariff import build_schedules
from custom_components.myenergi.tariff import describe_choices
from custom_components.myenergi.tariff import describe_schedules
from custom_components.myenergi.tariff import energy_setup_body
from custom_components.myenergi.tariff import find_provider_row
from custom_components.myenergi.tariff import location_update
from custom_components.myenergi.tariff import minutes_to_text
from custom_components.myenergi.tariff import missing_days
from custom_components.myenergi.tariff import myenergi_weekday
from custom_components.myenergi.tariff import parse_minutes
from custom_components.myenergi.tariff import pick_hub
from custom_components.myenergi.tariff import redact
from custom_components.myenergi.tariff import round_trip_matches
from custom_components.myenergi.tariff import safe_hub
from custom_components.myenergi.tariff import save_succeeded
from custom_components.myenergi.tariff import slots_to_bands
from custom_components.myenergi.tariff import tariff_kind
from custom_components.myenergi.tariff import validate_schedules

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

PROVIDERS = [
    {
        "energyProvider": "Octopus Energy",
        "tariffName": "Dual Rate (eg economy 7)",
        "tariffFriendlyName": "Economy 7",
        "isEconomy": "True",
        "isFlexible": "False",
        "guid": "guid-dual",
    },
    {
        "energyProvider": "Octopus Energy",
        "tariffName": "Agile",
        "tariffFriendlyName": "Agile Octopus",
        "isEconomy": "False",
        "isFlexible": "True",
        "guid": "guid-agile",
    },
    {
        "energyProvider": "British Gas",
        "tariffName": "Standard",
        "tariffFriendlyName": "Standard",
        "isEconomy": "False",
        "isFlexible": "False",
        "guid": "guid-standard",
    },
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


def test_bands_and_slots_round_trip():
    """A real day survives bands -> slots -> bands unchanged."""
    slots = bands_to_slots(REAL_BANDS)
    assert len(slots[7.0]) == 12
    assert len(slots[27.0]) == 36
    assert len(slots[7.0]) + len(slots[27.0]) == 48
    assert round_trip_matches(REAL_BANDS)


def test_slots_to_bands_groups_equal_prices():
    """Bands of one price are emitted together, in ascending slot order."""
    bands = slots_to_bands({7: [0, 1, 47], 27: [2, 3, 4]})
    assert bands == [
        {"fromMinutes": 0, "toMinutes": 60, "price": 7},
        {"fromMinutes": 1410, "toMinutes": 1440, "price": 7},
        {"fromMinutes": 60, "toMinutes": 150, "price": 27},
    ]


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
    ("value", "expected"),
    [
        ("00:00", 0),
        ("05:30", 330),
        ("23:30", 1410),
        ("24:00", 1440),
        ("13:00:00", 780),
        (330, 330),
    ],
)
def test_parse_minutes_accepts_times_and_minutes(value, expected):
    assert parse_minutes(value) == expected


@pytest.mark.parametrize("value", ["05:15", "25:00", "13:00:30", "teatime", None, True])
def test_parse_minutes_rejects_what_the_app_cannot_send(value):
    with pytest.raises(ValueError):
        parse_minutes(value)


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [(0, "00:00"), (330, "05:30"), (1410, "23:30"), (1440, "24:00")],
)
def test_minutes_to_text(minutes, expected):
    assert minutes_to_text(minutes) == expected


def test_build_schedules_sends_whole_pence():
    """The server returns floats; the app sends whole numbers."""
    built = build_schedules(
        [
            {
                "days": [1, 2, 3, 4, 5, 6, 0],
                "bands": [
                    {"from": "00:00", "to": "05:30", "price": 7.0},
                    {"from": "05:30", "to": "24:00", "price": 27.0},
                ],
            }
        ],
        "setup-id",
    )
    assert all(isinstance(band["price"], int) for band in built[0]["tariffs"])
    assert built[0]["energySetupId"] == "setup-id"
    assert built[0]["days"] == [1, 2, 3, 4, 5, 6, 0]


def test_build_schedules_splits_a_week_for_a_one_off_cheap_hour():
    """A weekday belongs to one schedule, so a single cheap day splits the week."""
    built = build_schedules(
        [
            {
                "days": [4],
                "bands": [
                    {"from": "00:00", "to": "05:30", "price": 7},
                    {"from": "05:30", "to": "13:00", "price": 27},
                    {"from": "13:00", "to": "14:00", "price": 1},
                    {"from": "14:00", "to": "23:30", "price": 27},
                    {"from": "23:30", "to": "24:00", "price": 7},
                ],
            },
            {
                "days": [1, 2, 3, 5, 6, 0],
                "bands": [
                    {"from": "00:00", "to": "05:30", "price": 7},
                    {"from": "05:30", "to": "23:30", "price": 27},
                    {"from": "23:30", "to": "24:00", "price": 7},
                ],
            },
        ],
        "setup-id",
    )
    assert len(built) == 2
    assert sorted(day for s in built for day in s["days"]) == [0, 1, 2, 3, 4, 5, 6]
    assert missing_days(built) == []


@pytest.mark.parametrize(
    ("schedules", "message"),
    [
        # A gap in the day.
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [
                        {"from": "00:00", "to": "05:00", "price": 7},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "exactly one price",
        ),
        # An overlap.
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [
                        {"from": "00:00", "to": "06:00", "price": 7},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "exactly one price",
        ),
        # A weekday in two schedules.
        (
            [
                {
                    "days": [1],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 7},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                },
                {
                    "days": [1],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 7},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                },
            ],
            "more than one schedule",
        ),
        # No days.
        (
            [{"days": [], "bands": [{"from": "00:00", "to": "24:00", "price": 7}]}],
            "at least one day",
        ),
        # A day outside 0-6.
        (
            [
                {
                    "days": [7],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 7},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "0-6",
        ),
        # Prices outside 1-99.
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 0},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "outside 1-99",
        ),
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 100},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "outside 1-99",
        ),
        # A fractional price.
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [
                        {"from": "00:00", "to": "05:30", "price": 7.5},
                        {"from": "05:30", "to": "24:00", "price": 27},
                    ],
                }
            ],
            "whole number",
        ),
        # One schedule with a single price gives nothing to optimise.
        (
            [
                {
                    "days": [1, 2, 3, 4, 5, 6, 0],
                    "bands": [{"from": "00:00", "to": "24:00", "price": 7}],
                }
            ],
            "nothing to optimise",
        ),
        # Structural problems.
        ([{"days": [1], "bands": []}], "non-empty"),
        ([{"bands": [{"from": "00:00", "to": "24:00", "price": 7}]}], "needs 'days'"),
        ([], "non-empty"),
        ([{"days": [1], "bands": [{"from": "00:00", "to": "24:00"}]}], "'price'"),
    ],
)
def test_build_schedules_rejects_bad_input(schedules, message):
    with pytest.raises(ValueError, match=message):
        build_schedules(schedules, "setup-id")


@pytest.mark.parametrize(
    "schedules,message",
    [
        (["nope"], "'days' and 'bands'"),
        ([{"days": [1], "bands": ["nope"]}], "'from'"),
    ],
)
def test_build_schedules_rejects_things_that_are_not_mappings(schedules, message):
    """A schedule or band of the wrong type is a TypeError, not a ValueError.

    async_set_tariff_prices catches both and reports them as
    ServiceValidationError, so the caller still sees a readable message.
    """
    with pytest.raises(TypeError, match=message):
        build_schedules(schedules, "setup-id")


def test_validate_schedules_accepts_a_real_schedule():
    validate_schedules(REAL_SCHEDULES)


def test_missing_days_names_the_days_a_save_would_blank():
    """Saving replaces the whole schedule, so a partial week clears the rest."""
    assert missing_days([{"days": [4]}]) == [0, 1, 2, 3, 5, 6]
    assert missing_days(REAL_SCHEDULES) == []
    assert missing_days([]) == [0, 1, 2, 3, 4, 5, 6]


def test_describe_schedules_is_readable():
    described = describe_schedules(REAL_SCHEDULES)
    assert described[0]["bands"][0] == {"from": "00:00", "to": "05:30", "price": 7.0}
    assert described[0]["days"] == [1, 2, 3, 4, 5, 6, 0]


@pytest.mark.parametrize(
    ("supplier", "tariff", "expected"),
    [
        ("Octopus Energy", "Dual Rate (eg economy 7)", "guid-dual"),
        ("  octopus energy ", "  agile  ", "guid-agile"),
        ("Octopus Energy", "Agile Octopus", "guid-agile"),
    ],
)
def test_find_provider_row(supplier, tariff, expected):
    assert find_provider_row(PROVIDERS, supplier, tariff)["guid"] == expected


@pytest.mark.parametrize(
    ("supplier", "tariff"),
    [("Octopus Energy", "Nope"), ("EDF", "Agile"), (None, None)],
)
def test_find_provider_row_returns_none_when_unknown(supplier, tariff):
    assert find_provider_row(PROVIDERS, supplier, tariff) is None


def test_describe_choices_lists_tariffs_then_falls_back_to_suppliers():
    assert "Agile" in describe_choices(PROVIDERS, "Octopus Energy")
    assert "British Gas" in describe_choices(PROVIDERS, "Unknown")


def test_energy_setup_body_uses_real_booleans():
    """The provider row carries text, but PUT /Location wants booleans."""
    stored = {"id": "setup-id", **dict.fromkeys(HOME_SETTINGS, False)}
    body = energy_setup_body(PROVIDERS[0], stored)
    assert body["isEconomy"] is True
    assert body["energyTariff"] == "Dual Rate (eg economy 7)"
    assert body["energyProviderId"] == "guid-dual"
    assert body["id"] == "setup-id"
    assert energy_setup_body(PROVIDERS[1], stored)["isEconomy"] is False


def test_energy_setup_body_keeps_a_stored_maximum_output():
    """maxPowerOutput is only sent when the account has one, as the website does."""
    stored = {"id": "setup-id", **dict.fromkeys(HOME_SETTINGS, False)}
    assert "maxPowerOutput" not in energy_setup_body(PROVIDERS[0], stored)
    stored["maxPowerOutput"] = 4
    assert energy_setup_body(PROVIDERS[0], stored)["maxPowerOutput"] == 4


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"status": True}, True),
        ({"status": 1}, True),
        ({"content": []}, True),
        ({"status": False}, False),
        ({"status": 0}, False),
        ({"status": "false"}, False),
        ({"status": ""}, False),
        (None, False),
        ([], False),
    ],
)
def test_save_succeeded(reply, expected):
    """The app treats a falsy status after a save as failure."""
    assert save_succeeded(reply) is expected


def test_pick_hub_prefers_the_polled_serial():
    hubs = [{"serialNo": "111", "hubId": "a"}, {"serialNo": "24047041", "hubId": "b"}]
    assert pick_hub(hubs, 24047041)["hubId"] == "b"
    assert pick_hub(hubs, 999)["hubId"] == "a"
    assert pick_hub([], 1) is None


def test_safe_hub_drops_the_hub_password():
    hub = safe_hub({"hubId": "a", "hubPassword": "secret", "locationCountryCode": ""})
    assert "hubPassword" not in hub
    assert hub["countryCode"] == "GB"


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


@pytest.mark.parametrize(
    ("location", "message"),
    [
        pytest.param({"address": {"id": 1}}, "no energySetup id", id="no-setup"),
        pytest.param(
            {"energySetup": {"id": "es-1"}, "address": {}},
            "no address id",
            id="no-address",
        ),
    ],
)
def test_location_update_refuses_an_incomplete_location(location, message):
    """A location without the ids a save needs is refused before writing."""
    with pytest.raises(TariffApiError, match=message):
        location_update(location, {})


def test_redact_masks_the_ids_of_the_install():
    """Users paste logs into public issues; the hub serial is the login name."""
    hub = {
        "hubId": "h-1",
        "serialNo": "10000000",
        "hubName": "My hub",
        "locationId": "l-1",
        "invitationId": "i-1",
        "countryCode": "NL",
    }
    out = redact({"hub": hub, "schedules": [{"hubId": "h-1"}]})

    assert out["hub"] == {
        **dict.fromkeys(hub, "**redacted**"),
        "countryCode": "NL",
    }
    assert out["schedules"] == [{"hubId": "**redacted**"}]
