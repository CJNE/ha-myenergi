"""Test setting up, reloading and unloading the myenergi integration.

Setup creates entities for the devices the cloud reports, and only those. A
device added later gets its entities after a reload, because entities are
created at setup. Until then the poll keeps working, logs nothing and
duplicates nothing.

If the first update fails, Home Assistant keeps the entry in "retrying",
creates no entity, and tries again later. When the cloud works again the entry
loads. A failed app login or location lookup does not stop the devices: only the
tariff waits for it (#812). A refused API key is different: retrying cannot help,
so Home Assistant asks for a new key instead.

Saving the options or changing a login reloads the integration. The entities
stay the same, the new update interval and app login are used from then on, and
saving while the
cloud is down does not leave the integration stuck.
"""

from collections.abc import Iterator
from datetime import timedelta
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from botocore.exceptions import EndpointConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongAppCredentials
from pymyenergi.exceptions import WrongCredentials
from syrupy.assertion import SnapshotAssertion

from custom_components.myenergi import async_remove_config_entry_device
from custom_components.myenergi import async_setup_entry
from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_PASSWORD
from custom_components.myenergi.const import CONF_SCAN_INTERVAL
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.const import DOMAIN
from custom_components.myenergi.coordinator import TARIFF_SCAN_INTERVAL

from . import MockConfigEntry
from . import async_fire_time_changed
from . import create_mock_myenergi_config_entry
from . import find_device
from . import get_entity_id
from . import load_diagnostics
from . import logged_problems
from . import next_poll
from . import poll_changed_site
from . import serials_with_entities
from . import set_up
from . import set_up_with_app_login
from . import states
from . import tariff_state
from . import without_devices
from .account_api import AccountApi
from .const import MOCK_APP_CONFIG
from .const import MOCK_CONFIG
from .hub_api import STATUS
from .hub_api import HubApi
from .hub_api import fake_hub

ALL_DEVICES = {
    "eddi": {"10000001", "10000002"},
    "harvi": {"10000011", "10000111"},
    "zappi": {"10000021", "10000321"},
}
EDDIS = ALL_DEVICES["eddi"]
ZAPPI = 10000321


async def test_setup_unload_and_reload_entry(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
) -> None:
    """The entry sets up, reloads and unloads; after that nothing is polled.

    Setup, reload and unload go through the config entries manager, as
    Home Assistant does them.
    """
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    loaded = states(hass, mock_config_entry)
    assert loaded
    assert STATE_UNAVAILABLE not in loaded.values()

    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert states(hass, mock_config_entry) == loaded

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    assert set(states(hass, mock_config_entry).values()) == {STATE_UNAVAILABLE}
    sent = len(mock_myenergi.requests)
    await next_poll(hass, freezer)
    assert len(mock_myenergi.requests) == sent


async def test_reload_with_a_platform_option_from_old_versions(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, mock_myenergi: HubApi
) -> None:
    """Old installs may store a disabled platform. Reloading must still work."""
    entry = create_mock_myenergi_config_entry(hass, options={"sensor": False})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert STATE_UNAVAILABLE not in states(hass, entry).values()
    assert logged_problems(caplog) == []


async def test_devices(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
    init_integration: ConfigEntry,
) -> None:
    """The hub and every myenergi device are registered with the right details.

    The snapshot has each device's identifiers, name, manufacturer, model and
    firmware.
    """
    # The job for the minimum supported Home Assistant version uses an older test
    # package whose device registry has other fields, so this runs in the main job.
    pytest.importorskip("pytest_homeassistant")
    devices = dr.async_entries_for_config_entry(
        device_registry, init_integration.entry_id
    )
    assert devices
    for device in devices:
        assert device == snapshot(name=device.name)


async def test_no_deprecated_use_of_the_device_registry(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, mock_myenergi: HubApi
) -> None:
    """Home Assistant does not warn about code that a later version breaks."""
    entry = create_mock_myenergi_config_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "stop working in Home Assistant" not in caplog.text


async def test_devices_are_linked_to_the_hub(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    device_registry: dr.DeviceRegistry,
    init_integration: ConfigEntry,
) -> None:
    """Home Assistant shows that every device is connected through the hub."""
    hub = find_hub_device(hass, init_integration, MOCK_CONFIG[CONF_USERNAME])
    others = [
        device
        for device in dr.async_entries_for_config_entry(
            device_registry, init_integration.entry_id
        )
        if device.id != hub.id
    ]

    assert len(others) == 6
    assert {device.via_device_id for device in others} == {hub.id}
    assert hub.via_device_id is None
    assert "via_device" not in caplog.text


# Clamp totals of a Zappi that older versions kept on a "Zappi clamps" device
@pytest.mark.parametrize(
    ("key", "disabled_by"),
    [
        pytest.param("power-ct_grid", None, id="total"),
        pytest.param("ct_grid", None, id="energy-total"),
        pytest.param("ct4.power", None, id="one-clamp"),
        pytest.param(
            "power-ct_grid", er.RegistryEntryDisabler.USER, id="disabled-by-user"
        ),
        pytest.param("power-ct_storage", None, id="no-longer-created"),
    ],
)
async def test_sensors_move_from_the_clamps_device_to_their_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_myenergi: HubApi,
    key: str,
    disabled_by: er.RegistryEntryDisabler | None,
) -> None:
    """The clamps device goes away; its sensors keep their entity id and name."""
    entry = create_mock_myenergi_config_entry(hass)
    zappi = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, 10000021)}
    )
    clamps = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "10000021-clamps")}
    )
    old = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}-10000021-{key}",
        config_entry=entry,
        device_id=clamps.id,
        suggested_object_id="my_old_sensor",
        disabled_by=disabled_by,
    )
    entity_registry.async_update_entity(old.entity_id, name="My name")

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    moved = entity_registry.async_get("sensor.my_old_sensor")
    assert moved is not None
    assert moved.device_id == zappi.id
    assert moved.name == "My name"
    assert moved.disabled_by is disabled_by
    assert device_registry.async_get(clamps.id) is None


async def test_clamps_device_of_an_unknown_device_stays(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_myenergi: HubApi,
) -> None:
    """Without a device to move to nothing is lost, and the user can delete it."""
    entry = create_mock_myenergi_config_entry(hass)
    clamps = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "10000099-clamps")}
    )
    total = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}-10000099-power-ct_grid",
        config_entry=entry,
        device_id=clamps.id,
    ).entity_id

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entity_registry.async_get(total).device_id == clamps.id
    assert await async_remove_config_entry_device(hass, entry, clamps)


@pytest.mark.parametrize(
    ("site", "kind", "serial", "field"),
    [
        ("eddi2_harvi2_zappi2", "zappi", 10000021, "ectt4"),
        ("eddi2_harvi2_zappi2", "eddi", 10000001, "ectt2"),
        ("libbi1", "libbi", 10000041, "ectt4"),
    ],
)
async def test_external_clamp_total_sits_on_its_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    site: str,
    kind: str,
    serial: int,
    field: str,
) -> None:
    """The total is a diagnostic sensor, with a name that differs from the hub's."""
    data = load_diagnostics(site)
    find_device(data, kind, serial)[field] = "Storage"
    await set_up(hass, mock_config_entry, data)

    prefix = f"{mock_config_entry.entry_id}-{serial}"
    total = entity_registry.async_get(
        get_entity_id(hass, "sensor", f"{prefix}-power-ct_storage")
    )
    assert total.original_name == "CT total storage power"
    assert total.entity_category is EntityCategory.DIAGNOSTIC
    device = device_registry.async_get(total.device_id)
    assert (DOMAIN, serial) in device.identifiers
    assert not [
        found.name
        for found in dr.async_entries_for_config_entry(
            device_registry, mock_config_entry.entry_id
        )
        if found.name.endswith(" clamps")
    ]


async def assert_delete_refused(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry, reason: str
) -> None:
    """Deleting the device fails, with a message that says why."""
    with pytest.raises(HomeAssistantError) as error:
        await async_remove_config_entry_device(hass, entry, device)
    assert error.value.translation_key == reason


async def test_refused_delete_shows_the_reason(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """The user reads what to do instead, not just "rejected by integration"."""
    hub = find_hub_device(hass, init_integration, MOCK_CONFIG[CONF_USERNAME])

    with pytest.raises(HomeAssistantError) as error:
        await async_remove_config_entry_device(hass, init_integration, hub)

    assert str(error.value) == (
        "myenergi still reports this device, so it cannot be deleted on its own. "
        "To remove everything, delete the myenergi integration entry"
    )


async def test_device_cannot_be_deleted_while_not_loaded(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Without a loaded entry it is not known which devices are still there."""
    hub = find_hub_device(hass, init_integration, MOCK_CONFIG[CONF_USERNAME])
    await hass.config_entries.async_unload(init_integration.entry_id)

    await assert_delete_refused(hass, init_integration, hub, "delete_not_loaded")


async def test_tariff_sensors_move_to_the_tariff_device(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """A tariff sensor from an older version moves and keeps its entity id."""
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    serial = MOCK_APP_CONFIG[CONF_USERNAME]
    devices = dr.async_get(hass)
    hub = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, serial)}
    )
    old = er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}-{serial}-energy_supplier",
        config_entry=entry,
        device_id=hub.id,
        suggested_object_id="my_old_supplier",
    )

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.my_old_supplier").state == "British Gas"
    tariff = devices.async_get(er.async_get(hass).async_get(old.entity_id).device_id)
    assert tariff.identifiers == {(DOMAIN, f"{entry.entry_id}-account")}
    assert tariff.name == f"{devices.async_get(hub.id).name} electricity tariff"
    assert tariff.model == "Electricity tariff"
    assert tariff.entry_type is dr.DeviceEntryType.SERVICE
    # Tariff data comes from the account, not through the hub
    assert tariff.via_device_id is None


async def test_account_device_becomes_the_tariff_device(
    hass: HomeAssistant, mock_myenergi: HubApi, account_api: AccountApi
) -> None:
    """The "account" device of 0.3.0 is kept and renamed."""
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    devices = dr.async_get(hass)
    old = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}-account")},
        name="Home account",
        model="Account",
    )

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    tariff = devices.async_get(old.id)
    assert tariff.name.endswith(" electricity tariff")


async def test_tariff_device_can_be_deleted_once_the_app_login_is_removed(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
) -> None:
    """Only the leftover tariff device can be deleted, not a device in use."""
    entry = await set_up_with_app_login(hass)
    devices = dr.async_get(hass)
    found = {
        identifier: device
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        for _, identifier in device.identifiers
    }
    account = found[f"{entry.entry_id}-account"]
    hub = found[MOCK_APP_CONFIG[CONF_USERNAME]]

    # Home Assistant asks this before it deletes a device. Its websocket command
    # is not used here, as it leaves a thread behind on older Home Assistant.
    await assert_delete_refused(hass, entry, account, "tariff_in_use")

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_APP_EMAIL: "", CONF_APP_PASSWORD: ""}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    await assert_delete_refused(hass, entry, hub, "device_in_use")
    assert await async_remove_config_entry_device(hass, entry, account)


@pytest.mark.parametrize(
    "kept",
    [
        pytest.param(("zappi",), id="only-zappi"),
        pytest.param(("eddi",), id="only-eddi"),
        pytest.param(("harvi",), id="only-harvi"),
        pytest.param((), id="hub-only"),
    ],
)
async def test_site_with_only_some_device_types(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    mock_config_entry: ConfigEntry,
    kept: tuple[str, ...],
) -> None:
    """A site that has only some device types gets entities for those only."""
    data = without_devices(
        load_diagnostics("eddi2_harvi2_zappi2"),
        *(kind for kind in ALL_DEVICES if kind not in kept),
    )

    await set_up(hass, mock_config_entry, data)

    expected = {"hub"}.union(*(ALL_DEVICES[kind] for kind in kept))
    assert serials_with_entities(hass, mock_config_entry) == expected
    assert logged_problems(caplog) == []


def _entities(hass: HomeAssistant, entry: ConfigEntry) -> list[er.RegistryEntry]:
    """Return the entities registered for the config entry."""
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@pytest.mark.parametrize(
    "first_refresh",
    [
        pytest.param({"side_effect": TimeoutException()}, id="timeout"),
        pytest.param({"side_effect": MyenergiException(503)}, id="server-error"),
        pytest.param({"side_effect": WrongAppCredentials()}, id="refused-app-login"),
        pytest.param({"return_value": {"status": -14}}, id="unexpected-reply"),
        # Not one of the library's errors, so the cause is not known
        pytest.param({"side_effect": Exception}, id="unexpected-error"),
    ],
)
async def test_first_update_fails_then_works(
    hass: HomeAssistant,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    first_refresh: dict,
) -> None:
    """A failed first update leaves the entry retrying, and a later try loads it."""
    with patch("pymyenergi.connection.Connection.get", **first_refresh):
        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert _entities(hass, mock_config_entry) == []
    # A passing failure opens no re-login form.
    assert hass.config_entries.flow.async_progress() == []

    # The cloud works again. Reloading runs the same setup that a retry does.
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _entities(hass, mock_config_entry)


async def test_refused_api_key_at_setup_asks_for_a_new_one(
    hass: HomeAssistant, mock_config_entry: ConfigEntry, mock_myenergi: HubApi
) -> None:
    """A refused API key at startup opens the re-login form instead of retrying."""
    with patch("pymyenergi.connection.Connection.get", side_effect=WrongCredentials):
        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["step_id"] for flow in flows] == ["reauth_confirm"]


@pytest.mark.parametrize(
    ("app_login", "location_lookup"),
    [
        pytest.param(
            EndpointConnectionError(endpoint_url="cognito"),
            None,
            id="app-login-no-internet",
        ),
        pytest.param(None, TimeoutException(), id="location-timeout"),
    ],
)
async def test_failed_app_login_does_not_block_the_hub(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    app_login: Exception | None,
    location_lookup: Exception | None,
) -> None:
    """Without the app login the devices work, and the tariff follows later (#812)."""
    account_api.cognito.authenticate.side_effect = app_login
    with patch(
        "pymyenergi.connection.Connection.discoverLocations",
        side_effect=location_lookup,
    ):
        entry = await set_up_with_app_login(hass)

    status = get_entity_id(hass, "sensor", "77889900ab-10000021-overall_status")
    assert hass.states.get(status).state != STATE_UNAVAILABLE
    assert tariff_state(hass, "energy_supplier").state == STATE_UNAVAILABLE

    # The internet is back: the next tariff poll signs in and finds the location.
    assert hass.config_entries.flow.async_progress() == []
    account_api.cognito.authenticate.side_effect = None
    account_api.requests.clear()
    await next_poll(hass, freezer, TARIFF_SCAN_INTERVAL)

    assert entry.state is ConfigEntryState.LOADED
    assert tariff_state(hass, "energy_supplier").state == "British Gas"
    assert ("GET", "/api/Location") in account_api.requests


async def _save_options(hass: HomeAssistant, entry: ConfigEntry, **user_input) -> None:
    """Open the options form, submit it, and wait for the reload to finish."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=user_input
    )
    await hass.async_block_till_done()


async def _polls_after(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hub: HubApi, seconds: int
) -> int:
    """Let time pass and return how many times the cloud was asked since."""
    polls = hub.requests.count(STATUS)
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    # A scheduled poll runs as a background task.
    await hass.async_block_till_done(wait_background_tasks=True)
    return hub.requests.count(STATUS) - polls


async def test_new_update_interval_after_saving_options(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_myenergi: HubApi,
    init_integration: ConfigEntry,
) -> None:
    """Saving a new interval reloads the entry, keeps its entities and polls at that pace."""
    before = states(hass, init_integration)
    await _save_options(hass, init_integration, **{CONF_SCAN_INTERVAL: 300})

    assert init_integration.state is ConfigEntryState.LOADED
    # The same entities, all with a value again.
    assert states(hass, init_integration).keys() == before.keys()
    assert STATE_UNAVAILABLE not in states(hass, init_integration).values()

    # The default interval is 60 seconds; the new one is 300.
    assert await _polls_after(hass, freezer, mock_myenergi, 200) == 0
    assert await _polls_after(hass, freezer, mock_myenergi, 110) == 1


async def test_update_interval_from_older_installs(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_myenergi: HubApi
) -> None:
    """An interval stored with the login data, as older releases did, is still used."""
    entry = create_mock_myenergi_config_entry(
        hass, data={**MOCK_CONFIG, CONF_SCAN_INTERVAL: 120}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # The default interval is 60 seconds; this one is 120.
    assert await _polls_after(hass, freezer, mock_myenergi, 100) == 0
    assert await _polls_after(hass, freezer, mock_myenergi, 30) == 1


async def test_new_app_login_used_after_reconfigure(
    hass: HomeAssistant, init_integration: ConfigEntry, account_api: AccountApi
) -> None:
    """An app login added under Reconfigure is used when the entry reloads."""
    result = await init_integration.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"next_step_id": "reconfigure_app"}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_APP_EMAIL: "me@example.com",
            CONF_APP_PASSWORD: "pw",
        },
    )
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.LOADED
    assert account_api.cognito_class.call_args.kwargs["username"] == "me@example.com"
    account_api.cognito.authenticate.assert_called_with(password="pw")
    assert ("GET", "/api/Location") in account_api.requests


async def test_saving_options_while_cloud_is_down(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """Saving options during an outage leaves the entry retrying, and it loads later."""
    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException):
        await _save_options(hass, init_integration, **{CONF_SCAN_INTERVAL: 120})

    assert init_integration.state is ConfigEntryState.SETUP_RETRY
    assert init_integration.options[CONF_SCAN_INTERVAL] == 120

    # The cloud works again. Reloading runs the same setup that a retry does.
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("other_entry_unique_id", "expected"),
    [
        pytest.param(None, MOCK_CONFIG[CONF_USERNAME], id="only-entry"),
        pytest.param(MOCK_CONFIG[CONF_USERNAME], None, id="hub-added-twice"),
    ],
)
async def test_old_entry_gets_the_hub_serial_as_unique_id(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    other_entry_unique_id: str | None,
    expected: str | None,
) -> None:
    """An entry from before unique ids gets one, unless another entry has it."""
    if other_entry_unique_id:
        MockConfigEntry(
            domain=DOMAIN,
            data=MOCK_CONFIG,
            unique_id=other_entry_unique_id,
            minor_version=2,
            disabled_by=ConfigEntryDisabler.USER,
        ).add_to_hass(hass)
    entry = create_mock_myenergi_config_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.unique_id == expected
    assert entry.minor_version == 4
    assert entry.data == MOCK_CONFIG


@pytest.mark.parametrize("stored_in", ["options", "data"])
@pytest.mark.parametrize(
    ("stored", "expected"),
    [(1, 10), (9, 10), (10, 10), (120, 120), (300, 300), (600, 300)],
)
async def test_update_interval_is_moved_inside_the_limits(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    stored_in: str,
    stored: int,
    expected: int,
) -> None:
    """A stored interval becomes at least 10 and at most 300 seconds."""
    settings = {"options": {}, "data": dict(MOCK_CONFIG)}
    settings[stored_in][CONF_SCAN_INTERVAL] = stored
    entry = MockConfigEntry(domain=DOMAIN, minor_version=2, **settings)
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == 4
    assert getattr(entry, stored_in)[CONF_SCAN_INTERVAL] == expected
    assert entry.runtime_data.devices.update_interval == timedelta(seconds=expected)


@pytest.mark.parametrize(
    "api_key",
    [
        pytest.param("new_api_key", id="new-key"),
        pytest.param(MOCK_CONFIG[CONF_PASSWORD], id="same-key"),
    ],
)
async def test_new_key_reloads_the_entry_once(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    init_integration: ConfigEntry,
    api_key: str,
) -> None:
    """Saving an API key sets the entry up again, once and without complaints."""
    result = await init_integration.start_reauth_flow(hass)

    with patch(
        "custom_components.myenergi.async_setup_entry", wraps=async_setup_entry
    ) as setup:
        await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: api_key}
        )
        await hass.async_block_till_done()

    assert setup.call_count == 1
    assert init_integration.state is ConfigEntryState.LOADED
    assert "update listener" not in caplog.text


async def test_reload_is_not_asked_twice_when_unload_is_instant(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
) -> None:
    """The entry may unload before the login change is done saving: still one reload.

    The update listener starts at once. A fast unload drops the listener before
    the flow looks for it.
    """
    result = await init_integration.start_reauth_flow(hass)

    with (
        patch("custom_components.myenergi.async_unload_entry", return_value=True),
        patch(
            "custom_components.myenergi.async_setup_entry", return_value=True
        ) as setup,
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: "new_api_key"}
        )
        await hass.async_block_till_done()

    assert setup.call_count == 1


def _unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Return the unique_id of every entity of the config entry."""
    return [
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    ]


@pytest.fixture(name="setups")
def setups_fixture() -> Iterator[MagicMock]:
    """Count how often the entry is set up."""
    with patch(
        "custom_components.myenergi.async_setup_entry", wraps=async_setup_entry
    ) as setup:
        yield setup


async def test_new_device_appears_by_itself(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    setups: MagicMock,
) -> None:
    """A device that the cloud starts to send gets its entities, after one reload."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, without_devices(full_site, "eddi"))
    before = _unique_ids(hass, mock_config_entry)
    assert not EDDIS & serials_with_entities(hass, mock_config_entry)

    for _ in range(3):
        await poll_changed_site(hass, freezer, full_site)

    after = _unique_ids(hass, mock_config_entry)
    assert EDDIS <= serials_with_entities(hass, mock_config_entry)
    assert len(after) == len(set(after))
    assert set(before) < set(after)
    assert STATE_UNAVAILABLE not in states(hass, mock_config_entry).values()
    assert setups.call_count == 2
    assert logged_problems(caplog) == []


async def test_first_device_of_an_empty_site_appears_by_itself(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    setups: MagicMock,
) -> None:
    """A hub that is set up before its first device needs no manual reload."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    empty = without_devices(full_site, "eddi", "zappi", "harvi")
    await set_up(hass, mock_config_entry, empty)

    await poll_changed_site(hass, freezer, full_site)

    assert EDDIS <= serials_with_entities(hass, mock_config_entry)
    assert setups.call_count == 2


async def test_returning_device_does_not_reload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    setups: MagicMock,
) -> None:
    """A device that drops out for a while still has its entities."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, full_site)

    await poll_changed_site(hass, freezer, without_devices(full_site, "eddi"))
    freezer.tick(timedelta(minutes=10))
    await poll_changed_site(hass, freezer, without_devices(full_site, "eddi"))
    await poll_changed_site(hass, freezer, full_site)

    assert setups.call_count == 1
    assert STATE_UNAVAILABLE not in states(hass, mock_config_entry).values()


async def test_no_reload_while_the_cloud_does_not_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    setups: MagicMock,
) -> None:
    """An outage says nothing about devices, also not when it ends."""
    full_site = load_diagnostics("eddi2_harvi2_zappi2")
    await set_up(hass, mock_config_entry, full_site)

    with patch("pymyenergi.connection.Connection.get", side_effect=TimeoutException()):
        await next_poll(hass, freezer)
    await poll_changed_site(hass, freezer, full_site)

    assert setups.call_count == 1


@pytest.mark.parametrize("site", ["zappi1"])
async def test_new_clamp_appears_by_itself(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: ConfigEntry,
    mock_myenergi: HubApi,
    setups: MagicMock,
) -> None:
    """A clamp that gets a type in the myenergi app gets its sensors.

    The type of clamp 6 can switch by a fault in the cloud: that reloads once.
    """
    site = load_diagnostics("zappi1")
    find_device(site, "zappi", ZAPPI)["ectt6"] = "None"
    await set_up(hass, mock_config_entry, site)
    before = set(_unique_ids(hass, mock_config_entry))
    assert f"77889900ab-{ZAPPI}-ct6.power" not in before

    for clamp_type in ("Monitor", "None", "Monitor", "None", "Monitor"):
        find_device(site, "zappi", ZAPPI)["ectt6"] = clamp_type
        await poll_changed_site(hass, freezer, site)

    assert set(_unique_ids(hass, mock_config_entry)) - before == {
        f"77889900ab-{ZAPPI}-ct6.power",
        f"77889900ab-{ZAPPI}-power-ct_monitor",
    }
    assert setups.call_count == 2


NEW_HUB = {CONF_USERNAME: "90000000", CONF_PASSWORD: "new_api_key"}


async def _replace_hub(hass: HomeAssistant, entry: ConfigEntry, user_input=NEW_HUB):
    """Reconfigure > I replaced my hub or gateway."""
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"next_step_id": "reconfigure_replace"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=user_input
    )
    await hass.async_block_till_done()
    return result


def find_hub_device(
    hass: HomeAssistant, entry: ConfigEntry, serial: str
) -> dr.DeviceEntry:
    """Return the hub device with this serial."""
    return next(
        device
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if (DOMAIN, serial) in device.identifiers
    )


def _entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    return {entity.entity_id for entity in _entities(hass, entry)}


@pytest.mark.parametrize("data", [MOCK_CONFIG, MOCK_APP_CONFIG], ids=["hub", "tariff"])
async def test_replaced_hub_keeps_entities(
    hass: HomeAssistant,
    mock_myenergi: HubApi,
    account_api: AccountApi,
    data: dict,
) -> None:
    """A new hub serial takes over the entities and the hub device of the old one."""
    entry = create_mock_myenergi_config_entry(hass, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    old_serial = data[CONF_USERNAME]
    new_serial = NEW_HUB[CONF_USERNAME]
    entity_ids = _entity_ids(hass, entry)
    unique_ids = set(_unique_ids(hass, entry))
    hub_id = find_hub_device(hass, entry, old_serial).id

    result = await _replace_hub(hass, entry)

    assert result["reason"] == "reconfigure_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == new_serial
    assert entry.data == {**data, **NEW_HUB}
    # The same entities, with the new serial in the unique ids that had the old one
    assert _entity_ids(hass, entry) == entity_ids
    assert set(_unique_ids(hass, entry)) == {
        unique_id.replace(old_serial, new_serial) for unique_id in unique_ids
    }
    assert find_hub_device(hass, entry, new_serial).id == hub_id


async def test_replaced_hub_device_is_found_the_current_way(
    hass: HomeAssistant,
    init_integration: ConfigEntry,
    area_registry: ar.AreaRegistry,
    device_registry: dr.DeviceRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The hub keeps its area, without a call that Home Assistant stops supporting."""
    hub = find_hub_device(hass, init_integration, MOCK_CONFIG[CONF_USERNAME])
    area = area_registry.async_create("Meter cupboard")
    device_registry.async_update_device(hub.id, area_id=area.id)

    await _replace_hub(hass, init_integration)

    new_hub = find_hub_device(hass, init_integration, NEW_HUB[CONF_USERNAME])
    assert new_hub.area_id == area.id
    assert "async_get_device`, which is deprecated" not in caplog.text


async def test_replaced_hub_must_share_a_device(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """A login that sees none of the known devices is another system: refused."""
    unique_ids = _unique_ids(hass, init_integration)
    other_site = without_devices(
        load_diagnostics("eddi2_harvi2_zappi2"), "eddi", "harvi", "zappi"
    )

    with fake_hub(other_site):
        result = await _replace_hub(hass, init_integration)

    assert result["errors"] == {"base": "no_known_devices"}
    assert init_integration.data == MOCK_CONFIG
    assert _unique_ids(hass, init_integration) == unique_ids


async def test_replaced_hub_already_added(
    hass: HomeAssistant, init_integration: ConfigEntry
) -> None:
    """A serial that has its own entry cannot be taken over."""
    MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_CONFIG, **NEW_HUB},
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)

    result = await _replace_hub(hass, init_integration)

    assert result["reason"] == "already_configured"
    assert init_integration.data == MOCK_CONFIG


def device_by_name(
    hass: HomeAssistant, entry: ConfigEntry, name: str
) -> dr.DeviceEntry:
    """Return the device of the entry with this name."""
    return next(
        device
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if device.name == name
    )


async def test_device_the_cloud_left_out_can_be_deleted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: ConfigEntry,
    site_data: dict,
) -> None:
    """A removed device can be deleted after 5 minutes, one still there cannot."""
    zappi = device_by_name(hass, init_integration, "Test Zappi 1")
    eddi = device_by_name(hass, init_integration, "Test Eddi 1")
    without_zappi = {
        **site_data,
        "devices": [group for group in site_data["devices"] if "zappi" not in group],
    }

    await poll_changed_site(hass, freezer, without_zappi)
    await assert_delete_refused(hass, init_integration, zappi, "device_in_use")

    freezer.tick(timedelta(minutes=5))
    assert await async_remove_config_entry_device(hass, init_integration, zappi)
    await assert_delete_refused(hass, init_integration, eddi, "device_in_use")


async def test_device_gone_before_a_restart_can_be_deleted(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    init_integration: ConfigEntry,
    site_data: dict,
) -> None:
    """A device that is no longer there at setup can be deleted at once."""
    zappi = device_by_name(hass, init_integration, "Test Zappi 1")
    hub = find_hub_device(hass, init_integration, MOCK_CONFIG[CONF_USERNAME])
    site_data["devices"] = [
        group for group in site_data["devices"] if "zappi" not in group
    ]

    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert await async_remove_config_entry_device(hass, init_integration, zappi)
    await assert_delete_refused(hass, init_integration, hub, "device_in_use")
