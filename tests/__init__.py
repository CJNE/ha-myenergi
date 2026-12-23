"""Tests for myenergi integration."""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi import DOMAIN
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.coordinator import SCAN_INTERVAL

# Home Assistant ships its own test package, pytest-homeassistant, from
# 2026.11. The CI job for the minimum supported Home Assistant still uses the
# older community package, so fall back to it (same pattern as Powercalc).
try:
    from pytest_homeassistant.common import MockConfigEntry
    from pytest_homeassistant.common import async_fire_time_changed  # noqa: F401
except ImportError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: F401

from .const import MOCK_APP_CONFIG
from .const import MOCK_CONFIG

TEST_CONFIG_ENTRY_ID = "77889900ab"

# Pass as the value to the set_device_field fixture to leave a field out.
REMOVED = object()


def get_entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    """Return the entity_id registered for a myenergi unique_id.

    Tests look entities up by unique_id, not by a hard-coded entity_id. The
    unique_id is the stable contract with users; Home Assistant changes how it
    builds new entity_ids between releases.
    """
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id, f"No {domain} entity with unique_id {unique_id}"
    return entity_id


def load_fixture_json(name: str) -> Any:
    """Load a JSON file from tests/fixtures/."""
    with open(f"tests/fixtures/{name}.json") as json_file:
        data = json.load(json_file)
        return data


# What the myenergi cloud reports about the hub. Every diagnostics file in
# tests/diagnostics/ is combined with this, so a user's download is all a test
# needs from a site.
HUB = {"asn": "s18.myenergi.net", "fwv": "3401S5.007"}
HUB_SERIAL = "10000000"
SITE_NAME = "Test Site"
# deviceClass in a diagnostics file -> (group in the cloud reply, key letter)
DEVICE_KINDS = {
    "EDDI": ("eddi", "E"),
    "HARVI": ("harvi", "H"),
    "LIBBI": ("libbi", "L"),
    "ZAPPI": ("zappi", "Z"),
}


def load_diagnostics(name: str) -> dict:
    """Load tests/diagnostics/<name>.json as the reply the myenergi cloud sends."""
    with open(f"tests/diagnostics/{name}.json") as json_file:
        return diagnostics_to_site(json.load(json_file))


def diagnostics_to_site(download: dict) -> dict:
    """Turn a diagnostics download into the reply the myenergi cloud sends.

    Only the `data` section is used; the others (home_assistant,
    custom_components, integration_manifest, setup_times, issues) may be there or
    not. `data` lists the devices as `{"devices": [...]}`, or, in older releases,
    as a dict keyed by serial. Each device keeps the serial it has in the file.
    The hub entry and the device names ("Test Zappi 1", numbered per kind in file
    order) are added here.
    """
    data = download["data"]
    devices = data["devices"] if "devices" in data else list(data.values())

    groups = {group: [] for group, _ in DEVICE_KINDS.values()}
    names = []
    for device in devices:
        group, letter = DEVICE_KINDS[device["deviceClass"]]
        groups[group].append(device)
        number = len(groups[group])
        names.append(
            {"key": f"{letter}{device['sno']}", "val": f"Test {group.title()} {number}"}
        )
    # The cloud lists Eddi, Zappi, Harvi, Libbi in that order.
    names.sort(key=lambda item: "EZHL".index(item["key"][0]))
    return {
        "keys": {
            f"H{HUB_SERIAL}": [*names, {"key": "siteName", "val": SITE_NAME}],
        },
        "devices": [{group: found} for group, found in groups.items()] + [HUB],
    }


def create_mock_myenergi_config_entry(
    hass: HomeAssistant,
    data: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> ConfigEntry:
    """Add a myenergi config entry to Home Assistant and return it."""
    config_entry: MockConfigEntry = MockConfigEntry(
        entry_id=TEST_CONFIG_ENTRY_ID,
        domain=DOMAIN,
        data=data or MOCK_CONFIG,
        title="",
        options=options or {},
    )
    config_entry.add_to_hass(hass)
    return config_entry


async def next_poll(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    interval: timedelta = SCAN_INTERVAL,
) -> None:
    """Move the clock to the next scheduled poll of the myenergi cloud and run it.

    Request the `freezer` fixture before `init_integration`, so the poll is
    scheduled on the frozen clock. The account tariff is polled less often:
    pass TARIFF_SCAN_INTERVAL to reach its next poll.
    """
    # A second more than the interval, as Home Assistant spreads polls over the second.
    freezer.tick(interval + timedelta(seconds=1))
    async_fire_time_changed(hass)
    # A scheduled poll runs as a background task.
    await hass.async_block_till_done(wait_background_tasks=True)


async def set_up_with_app_login(hass: HomeAssistant) -> ConfigEntry:
    """Set up an entry that has the app login, so it has the account tariff."""
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


def tariff_state(hass: HomeAssistant, key: str):
    """Return the state of a tariff sensor of the hub (energy_supplier, ...)."""
    unique_id = f"{TEST_CONFIG_ENTRY_ID}-{MOCK_CONFIG[CONF_USERNAME]}-{key}"
    return hass.states.get(get_entity_id(hass, "sensor", unique_id))


def states(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the state of every enabled entity of the config entry."""
    return {
        entity.entity_id: hass.states.get(entity.entity_id).state
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if not entity.disabled
    }


def logged_problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return errors from anywhere, and warnings from the integration or pymyenergi.

    Errors from Home Assistant itself count, because that is where an entity that
    raises while writing its state ends up.
    """
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.ERROR
        or (
            record.levelno >= logging.WARNING
            and record.name.startswith(("custom_components.myenergi", "pymyenergi"))
        )
    ]


def unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the unique_id of every entity of the config entry."""
    return {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def serials_with_entities(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the part of every unique_id that names a device (or the hub)."""
    return {
        entity.unique_id.split("-")[1]
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def find_device(data: dict, kind: str, serial: int) -> dict:
    """Return one device of a recorded site, so a test can change it."""
    return next(
        item
        for group in data["devices"]
        for key, devices in group.items()
        if key == kind
        for item in devices
        if item["sno"] == serial
    )


def without_devices(data: dict, *kinds: str) -> dict:
    """Return a copy of a recorded site with all devices of some kinds removed."""
    data = copy.deepcopy(data)
    for group in data["devices"]:
        for kind in kinds:
            if kind in group:
                group[kind] = []
    return data


@contextmanager
def cloud_sends(data: dict) -> Iterator[None]:
    """Make the mocked cloud send this site, with the recorded history."""
    with (
        patch("pymyenergi.client.MyenergiClient.fetch_data", return_value=data),
        patch(
            "pymyenergi.zappi.Zappi.fetch_history_data",
            return_value=load_fixture_json("history_zappi"),
        ),
        patch(
            "pymyenergi.eddi.Eddi.fetch_history_data",
            return_value=load_fixture_json("history_eddi"),
        ),
    ):
        yield


async def set_up(hass: HomeAssistant, entry: ConfigEntry, data: dict) -> None:
    """Set up the integration with a changed copy of a recorded site."""
    with cloud_sends(data):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def snapshot_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    entry: ConfigEntry,
    platform: Platform,
) -> None:
    """Set up one platform and snapshot every entity it creates.

    Core's way of testing entities: the snapshot holds each entity's registry
    entry (name, unique_id, device class, unit, category) and its state. Needs
    the fixture `mock_myenergi`. All entities are enabled by default today, and
    the test fails if one is not: then add `entity_registry_enabled_by_default`
    to the test and say in the pull request that the entity is off for users.
    """
    # The job for the minimum supported Home Assistant version uses an older test
    # package without this helper, so these tests only run in the main job.
    common = pytest.importorskip("pytest_homeassistant.common")
    with patch("custom_components.myenergi.PLATFORMS", [platform]):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    await common.snapshot_platform(hass, entity_registry, snapshot, entry.entry_id)


async def poll_changed_site(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, data: dict
) -> None:
    """Make the cloud send changed data, then run the next poll."""
    with cloud_sends(data):
        await next_poll(hass, freezer)


async def state_after_change(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    set_device_field,
    domain: str,
    serial: int,
    key: str,
    field: str,
    value,
) -> str:
    """Send `value` in `field`, poll, and return the entity's state.

    Also checks that the poll logged no errors, and no warnings from the
    integration or pymyenergi. (Moving the clock makes asyncio warn that the
    test task was slow; that warning is not about the integration.)
    """
    entity_id = get_entity_id(hass, domain, f"77889900ab-{serial}-{key}")
    caplog.clear()
    await set_device_field(serial, field, value)
    assert logged_problems(caplog) == []
    return hass.states.get(entity_id).state


# Errors for a failed command, with the message the user sees.
COMMAND_ERRORS = pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            TimeoutException(),
            "The myenergi cloud did not answer in time. Try again later",
        ),
        (
            MyenergiException(503),
            "The myenergi cloud refused the command (SERVICE_MAINTENANCE). Try again later",
        ),
    ],
    ids=["timeout", "server-error"],
)


async def assert_command_reaches_device(
    hass: HomeAssistant,
    target: str,
    serial: int,
    arguments: tuple,
    call,
) -> None:
    """Run call() and check that only this device received the command."""
    with patch(target, autospec=True) as mocked:
        await call()
        await hass.async_block_till_done()

    mocked.assert_called_once()
    device, *received = mocked.call_args.args
    assert device.serial_number == serial
    assert tuple(received) == arguments
    assert not mocked.call_args.kwargs


async def assert_failed_command(
    hass: HomeAssistant,
    domain: str,
    service: str,
    entity_id: str,
    data: dict,
    error: Exception,
    message: str,
) -> None:
    """Check a failed command shows a clear error, keeps the state and can be retried.

    The requests are stopped in the pymyenergi connection, so the library's own
    code runs. The user gets a Home Assistant error with a readable message, not
    the library's exception.
    """
    before = hass.states.get(entity_id).state
    call = {ATTR_ENTITY_ID: entity_id, **data}

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(side_effect=error)
    ) as failing:
        with pytest.raises(HomeAssistantError) as raised:
            await hass.services.async_call(domain, service, call, blocking=True)
    failing.assert_awaited_once()
    assert str(raised.value) == message
    assert hass.states.get(entity_id).state == before

    with patch(
        "pymyenergi.connection.Connection.get", AsyncMock(return_value={})
    ) as working:
        await hass.services.async_call(domain, service, call, blocking=True)
    working.assert_awaited_once()


class Cloud:
    """The site the cloud reports, apart from what the library remembers.

    pymyenergi writes a new value into its own data when it sends a command, so
    each poll gets a fresh copy of what the cloud really has. The `cloud` fixture
    puts one in place and counts the polls.
    """

    def __init__(self, site_data: dict) -> None:
        self.data = copy.deepcopy(site_data)
        self.polls = 0
        self.error: Exception | None = None

    def reply(self) -> dict:
        self.polls += 1
        if self.error:
            raise self.error
        return copy.deepcopy(self.data)

    def set_zappi(self, field: str, value: int) -> None:
        """Change a field of Test Zappi 1."""
        find_device(self.data, "zappi", 10000021)[field] = value


async def select_charge_mode(hass: HomeAssistant, option: str) -> None:
    """Choose a charge mode for Test Zappi 1, which starts on Eco+."""
    unique_id = f"{TEST_CONFIG_ENTRY_ID}-10000021-charge_mode"
    await hass.services.async_call(
        "select",
        "select_option",
        {
            ATTR_ENTITY_ID: get_entity_id(hass, "select", unique_id),
            "option": option,
        },
        blocking=True,
    )


async def wait_five_seconds(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, times: int = 1
) -> None:
    """Let five seconds pass, this many times."""
    for _ in range(times):
        await next_poll(hass, freezer, timedelta(seconds=4))
