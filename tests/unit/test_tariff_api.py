"""Test MyenergiTariffApi, the HTTP layer of the account tariff.

These drive the API object against a stub connection rather than the cloud, so
they cover the request paths, the invitationId handling and the error cases
without needing a Home Assistant instance.
"""

import pytest

from custom_components.myenergi.tariff import HOME_SETTINGS
from custom_components.myenergi.tariff import MyenergiTariffApi
from custom_components.myenergi.tariff import TariffApiError


class StubConnection:
    """The parts of pymyenergi's Connection that the tariff API touches."""

    def __init__(
        self, reply=None, app_email="a@b.c", app_password="pw", invitation_id=None
    ):
        self.app_email = app_email
        self.app_password = app_password
        self.invitation_id = invitation_id
        self._reply = reply
        self.calls = []

    async def get(self, path, oauth=False):
        self.calls.append(("get", path, oauth))
        return self._reply

    async def put(self, path, body, oauth=False):
        self.calls.append(("put", path, body, oauth))
        return {"status": 1}

    async def post(self, path, body, oauth=False):
        self.calls.append(("post", path, body, oauth))
        return {"status": 1}


def api_for(reply=None, **kwargs):
    conn = StubConnection(reply=reply, **kwargs)
    return MyenergiTariffApi(conn), conn


def test_available_needs_both_app_credentials():
    assert api_for()[0].available is True
    assert api_for(app_email="")[0].available is False
    assert api_for(app_password="")[0].available is False


async def test_get_refuses_without_credentials():
    api, _ = api_for(app_email="")
    with pytest.raises(TariffApiError, match="app credentials are needed"):
        await api.hubs()


async def test_get_refuses_an_empty_reply():
    api, _ = api_for(reply=None)
    with pytest.raises(TariffApiError, match="No reply"):
        await api.locations()


async def test_hubs_reads_the_nested_content():
    api, conn = api_for(reply={"content": {"hubs": [{"id": 1}]}})
    assert await api.hubs() == [{"id": 1}]
    assert conn.calls[0][1].endswith("/AccountAccess/Hubs")
    assert conn.calls[0][2] is True


async def test_hubs_tolerates_a_reply_with_no_hubs():
    api, _ = api_for(reply={})
    assert await api.hubs() == []


async def test_locations_and_providers_read_content():
    api, conn = api_for(reply={"content": [{"id": 7}]})
    assert await api.locations() == [{"id": 7}]
    assert await api.providers("IE") == [{"id": 7}]
    assert "countryCode=IE" in conn.calls[1][1]


async def test_providers_defaults_to_gb():
    api, conn = api_for(reply={"content": []})
    await api.providers()
    assert "countryCode=GB" in conn.calls[0][1]


async def test_current_provider_returns_content_as_is():
    api, conn = api_for(reply={"content": {"tariffName": "IOG"}})
    assert await api.current_provider("hub-1") == {"tariffName": "IOG"}
    assert "hubId=hub-1" in conn.calls[0][1]


async def test_price_schedules_adds_bare_invitation_id_for_an_owner():
    """An owner sends a valueless invitationId; pymyenergi adds a guest's own."""
    api, conn = api_for(reply={"content": [{"days": [1]}]})
    assert await api.price_schedules("hub-1") == [{"days": [1]}]
    assert conn.calls[0][1].endswith("&invitationId")


async def test_price_schedules_omits_invitation_id_for_a_guest():
    api, conn = api_for(reply={"content": []}, invitation_id="inv-9")
    await api.price_schedules("hub-1")
    assert "invitationId" not in conn.calls[0][1]


async def test_set_tariff_refuses_a_location_with_no_energy_setup():
    api, _ = api_for()
    with pytest.raises(TariffApiError, match="no energySetup id"):
        await api.set_tariff({"address": {"id": 1}}, {})


async def test_set_tariff_refuses_a_location_with_no_address_id():
    api, _ = api_for()
    with pytest.raises(TariffApiError, match="no address id"):
        await api.set_tariff({"energySetup": {"id": "es-1"}, "address": {}}, {})


async def test_set_tariff_puts_address_and_energy_setup():
    api, conn = api_for()
    location = {
        "energySetup": {"id": "es-1", **dict.fromkeys(HOME_SETTINGS, False)},
        "address": {"id": 1, "postCode": "AB1 2CD"},
    }
    row = {
        "energyProvider": "Octopus",
        "tariffName": "IOG",
        "guid": "guid-iog",
        "isEconomy": "True",
    }
    assert await api.set_tariff(location, row) == {"status": 1}

    method, path, body, oauth = conn.calls[0]
    assert method == "put"
    assert oauth is True
    assert path.endswith("/Location?invitationId")
    assert body["address"] == {"id": 1, "postCode": "AB1 2CD"}
    assert body["energySetup"]["id"] == "es-1"
    assert body["energySetup"]["energyProviderId"] == "guid-iog"
    assert body["energySetup"]["isEconomy"] is True


async def test_save_price_schedules_posts_only_the_fields_the_api_wants():
    api, conn = api_for()
    schedules = [
        {
            "days": [1, 2, 3, 4, 5, 6, 0],
            "energySetupId": "es-1",
            "tariffs": [
                {"fromMinutes": 0, "toMinutes": 330, "price": 7, "extra": "dropped"},
                {"fromMinutes": 330, "toMinutes": 1440, "price": 36},
            ],
        }
    ]
    assert await api.save_price_schedules(schedules) == {"status": 1}

    method, path, body, oauth = conn.calls[0]
    assert method == "post"
    assert oauth is True
    assert path.endswith("SaveDualTariffEnergyPrices?invitationId")
    assert body[0]["energySetupId"] == "es-1"
    assert body[0]["tariffs"][0] == {"fromMinutes": 0, "toMinutes": 330, "price": 7}


async def test_save_price_schedules_validates_before_sending():
    """A schedule the myenergi app would refuse never reaches the network."""
    api, conn = api_for()
    one_price = [
        {
            "days": [1, 2, 3, 4, 5, 6, 0],
            "energySetupId": "es-1",
            "tariffs": [{"fromMinutes": 0, "toMinutes": 1440, "price": 7}],
        }
    ]
    with pytest.raises(ValueError, match="nothing to optimise"):
        await api.save_price_schedules(one_price)
    assert conn.calls == []
