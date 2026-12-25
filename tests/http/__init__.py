"""HTTP tests: the real pymyenergi against a fake myenergi cloud.

This holds what the test files here share; conftest.py has the fixtures.
"""

import json
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.select import SERVICE_SELECT_OPTION
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import ATTR_OPTION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.myenergi import DOMAIN

from .. import REMOVED

HERE = Path(__file__).parent
SERVER = "s99.myenergi.net"  # the server the captured director names
ZAPPI = "10000002"

# The captured status says the Zappi last reported at 19:37:58 UTC.
LAST_SEEN = "2026-12-18T19:37:58+00:00"
LAST_SEEN_A_MINUTE_LATER = "2026-12-18T19:38:58+00:00"


def body(file: str) -> str:
    """Return the body of a captured reply: the text after the empty line."""
    return (HERE / file).read_text().split("\n\n", 1)[1].strip()


def login_then(body: str, server: str | None = None) -> Callable:
    """Answer like myenergi: refuse the first request, answer once it has a login.

    httpx sends no login at first, gets a 401 and sends the request again with
    it. A server names itself in its replies, unless a server is given.
    """

    def answer(request: httpx.Request) -> httpx.Response:
        if "Authorization" not in request.headers:
            return httpx.Response(
                401,
                headers={
                    "WWW-Authenticate": 'Digest realm="MyEnergi Telemetry", nonce="n", qop="auth"',
                    "X_MYENERGI-asn": "undefined",
                },
            )
        headers = {"X_MYENERGI-asn": server or request.url.host}
        return httpx.Response(200, headers=headers, content=body)

    return answer


def error_reply(status: int, server: str | None = SERVER) -> dict:
    """Return the arguments to make a route answer with an error status.

    Without a server the reply lacks the header that names it, as the error
    page of a proxy does.
    """
    headers = {"X_MYENERGI-asn": server} if server else {}
    return {"return_value": httpx.Response(status, headers=headers)}


async def set_up_cloud(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def logged_in_requests(cloud: respx.MockRouter) -> list[httpx.Request]:
    """Return the requests the cloud got with a login, not the ones it refused."""
    return [c.request for c in cloud.calls if "Authorization" in c.request.headers]


async def next_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run the next poll of the myenergi cloud."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def zappi_entity_id(
    hass: HomeAssistant, domain: str, entry: ConfigEntry, key: str
) -> str:
    """Return the entity_id of one of the Zappi's entities, looked up by unique_id."""
    unique_id = f"{entry.entry_id}-{ZAPPI}-{key}"
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def last_seen(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's "Last seen" sensor."""
    entity_id = zappi_entity_id(hass, "sensor", entry, "device_data_timestamp")
    return hass.states.get(entity_id).state


def charge_mode(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the state of the Zappi's charge mode select."""
    entity_id = zappi_entity_id(hass, SELECT_DOMAIN, entry, "charge_mode")
    return hass.states.get(entity_id).state


def select_eco(hass: HomeAssistant, entry: ConfigEntry):
    """Pick Eco in the Zappi's charge mode select, as a user does."""
    return hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: zappi_entity_id(hass, SELECT_DOMAIN, entry, "charge_mode"),
            ATTR_OPTION: "Eco",
        },
        blocking=True,
    )


def problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the warnings and errors logged by the integration or pymyenergi."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
    ]


def status_with(**changes) -> str:
    """Return the captured status with fields of the Zappi changed.

    Pass REMOVED as a value to leave the field out.
    """
    status = json.loads(body("read/status.txt"))
    zappi = next(group["zappi"][0] for group in status if "zappi" in group)
    for field, value in changes.items():
        if value is REMOVED:
            zappi.pop(field, None)
        else:
            zappi[field] = value
    return json.dumps(status)


def send_status(cloud: respx.MockRouter, status: str) -> None:
    """Make the cloud answer the next status requests with this body."""
    cloud["status"].mock(side_effect=login_then(status))


def entity_states(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the state of every entity of the entry, by unique_id without its id."""
    return {
        entity.unique_id.removeprefix(f"{entry.entry_id}-"): hass.states.get(
            entity.entity_id
        ).state
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
