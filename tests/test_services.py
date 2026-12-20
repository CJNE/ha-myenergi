"""Test the myenergi actions (services).

Device actions (boost, stop boost, unlock) target a device's select entity.
Rows run once per device of that kind, so a command that reaches the wrong
device fails. To cover a new action, add a row.

The tariff actions (set_tariff_prices, set_energy_tariff) work on the account
tariff. Their handlers are closures inside _async_setup_tariff_services, so
they are exercised the way a user reaches them: register the services against
a stub coordinator in hass.data, then call them. That also covers the token
refresh and the location lookup, neither of which has a seam of its own.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi import SERVICE_SET_ENERGY_TARIFF
from custom_components.myenergi import SERVICE_SET_TARIFF_PRICES
from custom_components.myenergi import _async_setup_tariff_services
from custom_components.myenergi.const import DOMAIN

from . import COMMAND_ERRORS
from . import assert_command_reaches_device
from . import assert_failed_command
from . import get_entity_id

ENTRY = "77889900ab"
EDDIS = [10000001, 10000002]
ZAPPIS = [10000021, 10000321]
SITE = pytest.mark.parametrize("site", ["eddi2_harvi2_zappi2"])


@SITE
@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("serials", "select", "action", "data", "target", "arguments"),
    [
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_boost",
            {"amount": "44"},
            "pymyenergi.zappi.Zappi.start_boost",
            (44.0,),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_smart_boost",
            {"amount": "11", "when": "12:13:14"},
            "pymyenergi.zappi.Zappi.start_smart_boost",
            (11.0, "1213"),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_stop_boost",
            {},
            "pymyenergi.zappi.Zappi.stop_boost",
            (),
        ),
        (
            ZAPPIS,
            "charge_mode",
            "myenergi_unlock",
            {},
            "pymyenergi.zappi.Zappi.unlock",
            (),
        ),
        (
            EDDIS,
            "operating_mode",
            "myenergi_eddi_boost",
            {"target": "Heater 1", "time": 44},
            "pymyenergi.eddi.Eddi.manual_boost",
            ("Heater 1", 44.0),
        ),
    ],
)
async def test_action_sends_command(
    hass: HomeAssistant,
    serials: list[int],
    select: str,
    action: str,
    data: dict,
    target: str,
    arguments: tuple,
) -> None:
    """A myenergi action sends its command to the targeted device only."""
    for serial in serials:
        entity_id = get_entity_id(hass, "select", f"{ENTRY}-{serial}-{select}")
        await assert_command_reaches_device(
            hass,
            target,
            serial,
            arguments,
            lambda entity_id=entity_id: hass.services.async_call(
                DOMAIN,
                action,
                {ATTR_ENTITY_ID: entity_id, **data},
                blocking=True,
            ),
        )


@SITE
@pytest.mark.usefixtures("init_integration")
@pytest.mark.parametrize(
    ("action", "unique_id"),
    [
        pytest.param(
            "myenergi_stop_boost",
            f"{ENTRY}-10000321-charge_mode",
            id="zappi-stop-boost-action",
        ),
    ],
)
@COMMAND_ERRORS
async def test_failed_command(
    hass: HomeAssistant,
    action: str,
    unique_id: str,
    error: Exception,
    message: str,
) -> None:
    """A failed command shows a clear error, leaves the state alone and can be retried."""
    await assert_failed_command(
        hass,
        DOMAIN,
        action,
        get_entity_id(hass, SELECT_DOMAIN, unique_id),
        {},
        error,
        message,
    )


PROVIDERS = [
    {
        "energyProvider": "Octopus",
        "tariffName": "Intelligent Octopus Go",
        "guid": "guid-iog",
        "isEconomy": "True",
        "isFlexible": "False",
    }
]

LOCATION = {
    "address": {"id": 11, "postCode": "AB1 2CD"},
    "energySetup": {"id": "es-1"},
}

TWO_BAND_DAY = [
    {"from": "00:00", "to": "05:30", "price": 7},
    {"from": "05:30", "to": "24:00", "price": 36},
]

EVERY_DAY = [{"days": [1, 2, 3, 4, 5, 6, 0], "bands": TWO_BAND_DAY}]


class StubTariffApi:
    """Stands in for MyenergiTariffApi, recording what the services ask of it."""

    def __init__(
        self, locations=None, providers=None, save_reply=None, token_failures=0
    ):
        self._locations = [LOCATION] if locations is None else locations
        self._providers = PROVIDERS if providers is None else providers
        self.save_reply = {"status": 1} if save_reply is None else save_reply
        self.saved = None
        self.set_to = None
        self.token_refreshes = 0
        # How many of the first refreshes myenergi should reject.
        self.token_failures = token_failures
        self.connection = SimpleNamespace(checkAndUpdateToken=self._count_token_refresh)

    def _count_token_refresh(self):
        self.token_refreshes += 1
        if self.token_failures:
            self.token_failures -= 1
            raise WrongCredentials("token refresh rejected")

    async def locations(self):
        return self._locations

    async def providers(self, country_code):
        self.country_code = country_code
        return self._providers

    async def save_price_schedules(self, schedules):
        self.saved = schedules
        return self.save_reply

    async def set_tariff(self, location, row):
        self.set_to = (location, row)
        return self.save_reply


def make_coordinator(api=None, data=None):
    """A stub tariff coordinator of the shape the services expect."""
    return SimpleNamespace(
        api=api or StubTariffApi(),
        data=data if data is not None else {"hub": {"locationId": 11}},
        async_request_refresh=AsyncMock(),
    )


async def register(hass: HomeAssistant, coordinator=None):
    """Put a coordinator in hass.data and register the services against it."""
    coordinator = coordinator or make_coordinator()
    hass.data[DOMAIN] = {"entry-1": SimpleNamespace(tariff=coordinator)}
    await _async_setup_tariff_services(hass)
    return coordinator


async def set_prices(hass: HomeAssistant, schedules):
    await hass.services.async_call(
        DOMAIN, SERVICE_SET_TARIFF_PRICES, {"schedules": schedules}, blocking=True
    )


async def set_tariff(hass: HomeAssistant, supplier, tariff):
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_ENERGY_TARIFF,
        {"supplier": supplier, "tariff": tariff},
        blocking=True,
    )


async def test_services_are_registered_once(hass: HomeAssistant):
    await register(hass)
    assert hass.services.has_service(DOMAIN, SERVICE_SET_TARIFF_PRICES)
    assert hass.services.has_service(DOMAIN, SERVICE_SET_ENERGY_TARIFF)
    # A second entry must not trip over the first one's registration.
    await _async_setup_tariff_services(hass)


async def test_set_prices_refuses_when_no_tariff_coordinator_exists(
    hass: HomeAssistant,
):
    await register(hass)
    hass.data[DOMAIN] = {"entry-1": SimpleNamespace(tariff=None)}
    with pytest.raises(ServiceValidationError, match="No myenergi account tariff"):
        await set_prices(hass, EVERY_DAY)


async def test_set_prices_saves_and_refreshes(hass: HomeAssistant):
    coordinator = await register(hass)
    await set_prices(hass, EVERY_DAY)

    assert coordinator.api.saved is not None
    saved = coordinator.api.saved[0]
    assert saved["energySetupId"] == "es-1"
    assert saved["tariffs"][0] == {"fromMinutes": 0, "toMinutes": 330, "price": 7.0}
    # One refresh per remote call: the location lookup, then the save.
    assert coordinator.api.token_refreshes == 2
    assert coordinator.async_request_refresh.called


async def test_set_prices_takes_the_setup_id_from_a_stored_schedule(
    hass: HomeAssistant,
):
    """When a schedule is already stored, no location lookup is needed."""
    api = StubTariffApi(locations=[])
    coordinator = await register(
        hass,
        make_coordinator(
            api=api,
            data={"hub": {"locationId": 11}, "schedules": [{"energySetupId": "es-9"}]},
        ),
    )
    await set_prices(hass, EVERY_DAY)
    assert coordinator.api.saved[0]["energySetupId"] == "es-9"


async def test_set_prices_rejects_a_band_that_is_not_a_mapping(hass: HomeAssistant):
    """The TypeError from build_schedules must surface as a validation error."""
    await register(hass)
    with pytest.raises(ServiceValidationError, match="'from'"):
        await set_prices(hass, [{"days": [1], "bands": ["nope"]}])


async def test_set_prices_rejects_a_schedule_with_a_bad_value(hass: HomeAssistant):
    await register(hass)
    with pytest.raises(ServiceValidationError, match="whole numbers"):
        await set_prices(hass, [{"days": ["Monday"], "bands": TWO_BAND_DAY}])


async def test_set_prices_warns_when_days_are_left_with_no_prices(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
):
    """A partial save silently drops the other days, so it must be loud."""
    await register(hass)
    await set_prices(hass, [{"days": [1], "bands": TWO_BAND_DAY}])
    assert "no prices at all" in caplog.text


async def test_set_prices_raises_when_myenergi_refuses_the_save(hass: HomeAssistant):
    await register(hass, make_coordinator(api=StubTariffApi(save_reply={"status": 0})))
    with pytest.raises(HomeAssistantError, match="did not accept"):
        await set_prices(hass, EVERY_DAY)


async def test_set_prices_fails_when_the_location_has_no_energy_setup(
    hass: HomeAssistant,
):
    api = StubTariffApi(locations=[{"address": {"id": 11}}])
    await register(hass, make_coordinator(api=api))
    with pytest.raises(HomeAssistantError, match="no energy setup"):
        await set_prices(hass, EVERY_DAY)


async def test_location_falls_back_to_the_only_one(hass: HomeAssistant):
    """A hub whose locationId matches nothing still works if there is just one."""
    api = StubTariffApi(locations=[LOCATION])
    coordinator = await register(
        hass, make_coordinator(api=api, data={"hub": {"locationId": 999}})
    )
    await set_prices(hass, EVERY_DAY)
    assert coordinator.api.saved[0]["energySetupId"] == "es-1"


async def test_location_is_ambiguous_with_several_and_no_match(hass: HomeAssistant):
    api = StubTariffApi(
        locations=[
            {"address": {"id": 1}, "energySetup": {"id": "a"}},
            {"address": {"id": 2}, "energySetup": {"id": "b"}},
        ]
    )
    await register(hass, make_coordinator(api=api, data={"hub": {"locationId": 999}}))
    with pytest.raises(HomeAssistantError, match="which myenergi location"):
        await set_prices(hass, EVERY_DAY)


async def test_a_rejected_token_is_refreshed_and_the_call_retried(
    hass: HomeAssistant,
):
    """pymyenergi does not retry a 401 itself, so the service layer must."""
    api = StubTariffApi()
    attempts = []

    async def fail_once(schedules):
        attempts.append(schedules)
        if len(attempts) == 1:
            raise WrongCredentials("stale token")
        api.saved = schedules
        return {"status": 1}

    api.save_price_schedules = fail_once
    coordinator = await register(hass, make_coordinator(api=api))

    await set_prices(hass, EVERY_DAY)
    assert len(attempts) == 2
    # Location lookup, first save attempt, then the refresh before the retry.
    assert coordinator.api.token_refreshes == 3
    assert coordinator.api.saved is not None


async def test_credentials_rejected_twice_becomes_a_clear_error(hass: HomeAssistant):
    api = StubTariffApi()

    async def always_fail(schedules):
        raise WrongCredentials("bad password")

    api.save_price_schedules = always_fail
    await register(hass, make_coordinator(api=api))

    with pytest.raises(HomeAssistantError, match="rejected the app credentials"):
        await set_prices(hass, EVERY_DAY)


async def test_set_energy_tariff_sends_the_matching_provider_row(
    hass: HomeAssistant,
):
    coordinator = await register(hass)
    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")

    location, row = coordinator.api.set_to
    assert location == LOCATION
    assert row["guid"] == "guid-iog"
    assert coordinator.async_request_refresh.called


async def test_set_energy_tariff_defaults_the_country_to_gb(hass: HomeAssistant):
    coordinator = await register(hass, make_coordinator(data={"hub": {}}))
    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")
    assert coordinator.api.country_code == "GB"


async def test_set_energy_tariff_uses_the_hub_country(hass: HomeAssistant):
    coordinator = await register(
        hass, make_coordinator(data={"hub": {"countryCode": "IE", "locationId": 11}})
    )
    await set_tariff(hass, "Octopus", "Intelligent Octopus Go")
    assert coordinator.api.country_code == "IE"


async def test_set_energy_tariff_lists_the_choices_when_the_tariff_is_unknown(
    hass: HomeAssistant,
):
    await register(hass)
    with pytest.raises(ServiceValidationError, match="Intelligent Octopus Go"):
        await set_tariff(hass, "Octopus", "No Such Tariff")


async def test_set_energy_tariff_raises_when_myenergi_refuses(hass: HomeAssistant):
    await register(hass, make_coordinator(api=StubTariffApi(save_reply={"status": 0})))
    with pytest.raises(HomeAssistantError, match="did not accept the new tariff"):
        await set_tariff(hass, "Octopus", "Intelligent Octopus Go")


async def test_a_rejected_initial_token_refresh_is_retried(hass: HomeAssistant):
    """A wrong app password is rejected by the refresh, not by the call itself.

    The first checkAndUpdateToken has to be inside the retry for that to produce
    the intended error rather than escaping raw (review finding on PR #811).
    """
    api = StubTariffApi(token_failures=1)
    coordinator = await register(hass, make_coordinator(api=api))

    await set_prices(hass, EVERY_DAY)
    assert coordinator.api.saved is not None


async def test_a_token_refresh_rejected_twice_becomes_a_clear_error(
    hass: HomeAssistant,
):
    api = StubTariffApi(token_failures=99)
    await register(hass, make_coordinator(api=api))

    with pytest.raises(HomeAssistantError, match="rejected the app credentials"):
        await set_prices(hass, EVERY_DAY)
