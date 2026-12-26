"""Test myenergi config flow."""

from unittest.mock import ANY
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from botocore.exceptions import EndpointConnectionError
from homeassistant import config_entries
from homeassistant import data_entry_flow
from homeassistant.data_entry_flow import InvalidData
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_FAST_HISTORY
from custom_components.myenergi.const import CONF_HISTORY_INTERVAL
from custom_components.myenergi.const import CONF_PASSWORD
from custom_components.myenergi.const import CONF_SCAN_INTERVAL
from custom_components.myenergi.const import CONF_SOLAR_ENERGY_SENSOR
from custom_components.myenergi.const import CONF_SOLAR_POWER_SENSOR
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.const import DOCS_URL
from custom_components.myenergi.const import DOMAIN

from . import MockConfigEntry
from .const import MOCK_APP_CONFIG
from .const import MOCK_CONFIG

HUB_INPUT = {
    CONF_USERNAME: MOCK_CONFIG[CONF_USERNAME],
    CONF_PASSWORD: MOCK_CONFIG[CONF_PASSWORD],
}
APP_INPUT = {
    CONF_APP_EMAIL: MOCK_APP_CONFIG[CONF_APP_EMAIL],
    CONF_APP_PASSWORD: MOCK_APP_CONFIG[CONF_APP_PASSWORD],
}

# What the options form fills in when these fields are left alone
HISTORY_DEFAULTS = {CONF_HISTORY_INTERVAL: 5, CONF_FAST_HISTORY: True}


async def _submit_hub_login(hass):
    """Start the setup flow and fill in the hub login."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=HUB_INPUT
    )


async def _submit_app_login(hass, result, user_input):
    """Fill in (or, with no input, skip) the app login step."""
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=user_input
    )


@pytest.fixture(autouse=True)
async def bypass_setup_fixture(hass):
    """Skip the setup of the integration: these tests only check the config flow."""
    with (
        patch(
            "custom_components.myenergi.async_setup",
            return_value=True,
        ),
        patch(
            "custom_components.myenergi.async_setup_entry",
            return_value=True,
        ),
    ):
        yield
        # A flow can leave a reload running. Finish it here, or it sets up the
        # real integration during shutdown, which can reach the real cloud
        await hass.async_block_till_done()


async def test_successful_config_flow(hass, mock_myenergi):
    """The hub login comes first, then the app login, which can be skipped."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"
    # Translations may not contain URLs (Hassfest rule), so the help link is
    # passed in as a placeholder.
    assert result["description_placeholders"] == {"docs_url": DOCS_URL}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=HUB_INPUT
    )
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "app"

    result = await _submit_app_login(hass, result, {})

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Site"
    assert result["data"] == MOCK_CONFIG
    assert result["result"]


async def test_config_flow_checks_and_stores_the_app_login(hass, mock_myenergi):
    """An app login is checked and stored with the hub login."""
    result = await _submit_hub_login(hass)

    # The app login is checked against the Cognito service; keep it offline.
    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock()
        result = await _submit_app_login(hass, result, APP_INPUT)

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"] == MOCK_APP_CONFIG
    connection.return_value.discoverLocations.assert_awaited_once()


@pytest.mark.parametrize("field", [CONF_APP_EMAIL, CONF_APP_PASSWORD])
async def test_config_flow_needs_both_app_fields(hass, mock_myenergi, field):
    """Half an app login is refused, and clearing it lets the user skip."""
    result = await _submit_hub_login(hass)

    result = await _submit_app_login(hass, result, {field: APP_INPUT[field]})

    assert result["step_id"] == "app"
    assert result["errors"] == {"base": "app_incomplete"}

    result = await _submit_app_login(hass, result, {})
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"] == MOCK_CONFIG


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        pytest.param(Exception, "unknown", id="unexpected-error"),
        pytest.param(MyenergiException, "cannot_connect", id="server-error"),
        pytest.param(WrongCredentials, "invalid_auth", id="wrong-credentials"),
        pytest.param(TimeoutException, "timeout_connect", id="timeout"),
    ],
)
async def test_failed_hub_login_then_retry(hass, mock_myenergi, exception, error):
    """A failed hub login shows the reason, and submitting again works."""
    with patch("pymyenergi.connection.Connection.get", side_effect=exception):
        result = await _submit_hub_login(hass)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=HUB_INPUT
    )
    assert result["step_id"] == "app"


def _cognito_error(code):
    return ClientError({"Error": {"Code": code, "Message": "Refused"}}, "InitiateAuth")


@pytest.mark.parametrize(
    ("target", "exception", "error"),
    [
        pytest.param(
            "pymyenergi.connection.Cognito",
            _cognito_error("NotAuthorizedException"),
            "app_auth",
            id="wrong-password",
        ),
        pytest.param(
            "pymyenergi.connection.Cognito",
            _cognito_error("UserNotFoundException"),
            "app_auth",
            id="wrong-email",
        ),
        pytest.param(
            "pymyenergi.connection.Cognito",
            _cognito_error("PasswordResetRequiredException"),
            "app_auth",
            id="password-reset",
        ),
        pytest.param(
            "pymyenergi.connection.Cognito",
            _cognito_error("UserNotConfirmedException"),
            "app_auth",
            id="unconfirmed",
        ),
        pytest.param(
            "pymyenergi.connection.Cognito",
            _cognito_error("InternalErrorException"),
            "cannot_connect",
            id="cognito-broken",
        ),
        pytest.param(
            "pymyenergi.connection.Cognito",
            EndpointConnectionError(endpoint_url="x"),
            "cannot_connect",
            id="no-internet",
        ),
        pytest.param(
            "pymyenergi.connection.Connection.discoverLocations",
            TimeoutException(),
            "timeout_connect",
            id="location-timeout",
        ),
        pytest.param(
            "pymyenergi.connection.Connection.discoverLocations",
            WrongCredentials(),
            "app_auth",
            id="location-refused",
        ),
        pytest.param(
            "pymyenergi.connection.Connection.discoverLocations",
            KeyError("content"),
            "unknown",
            id="unexpected-reply",
        ),
    ],
)
async def test_failed_app_login_then_retry(
    hass, mock_myenergi, caplog, target, exception, error
):
    """A failed app login shows its own error, and submitting again works.

    Only an unexpected failure logs a traceback.
    """
    result = await _submit_hub_login(hass)

    # Fake the whole Cognito class: creating one fetches signing keys online.
    with (
        patch("pymyenergi.connection.Cognito"),
        patch("pymyenergi.connection.Connection.discoverLocations"),
    ):
        with patch(target, side_effect=exception):
            result = await _submit_app_login(hass, result, APP_INPUT)

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "app"
        assert result["errors"] == {"base": error}
        assert ("Traceback" in caplog.text) == (error == "unknown")

        result = await _submit_app_login(hass, result, APP_INPUT)

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"] == MOCK_APP_CONFIG


async def test_config_flow_sets_unique_id_from_hub_serial(hass, mock_myenergi):
    """The new entry's unique_id is the hub serial."""
    result = await _submit_hub_login(hass)
    result = await _submit_app_login(hass, result, {})

    assert result["result"].unique_id == MOCK_CONFIG[CONF_USERNAME]


@pytest.mark.parametrize(
    "existing_unique_id",
    [
        pytest.param(MOCK_CONFIG[CONF_USERNAME], id="entry-with-unique-id"),
        pytest.param(None, id="entry-from-before-unique-ids"),
    ],
)
async def test_config_flow_aborts_for_a_hub_already_added(
    hass, mock_myenergi, existing_unique_id
):
    """The same hub cannot be added twice, also next to an older entry without unique_id."""
    MockConfigEntry(
        domain=DOMAIN, data=MOCK_CONFIG, unique_id=existing_unique_id
    ).add_to_hass(hass)

    result = await _submit_hub_login(hass)

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow(hass):
    """Test an options flow."""
    # Create a new MockConfigEntry and add to HASS (we're bypassing config
    # flow entirely)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)

    # Initialize an options flow
    await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    # Verify that the first options step is a user form
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"
    # Logins are changed under Reconfigure, not here
    assert list(result["data_schema"].schema) == [
        CONF_SCAN_INTERVAL,
        CONF_HISTORY_INTERVAL,
        CONF_FAST_HISTORY,
        CONF_SOLAR_POWER_SENSOR,
        CONF_SOLAR_ENERGY_SENSOR,
    ]

    # Enter some fake data into the form
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_SCAN_INTERVAL: 22},
    )

    # Verify that the flow finishes
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY

    # Verify that the options were updated
    assert entry.options == {CONF_SCAN_INTERVAL: 22, **HISTORY_DEFAULTS}


async def test_options_flow_sets_and_clears_the_solar_sensor(hass):
    """The solar sensor is optional, and emptying the field removes it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=MOCK_CONFIG,
        options={CONF_SCAN_INTERVAL: 22},
        entry_id="test",
    )
    entry.add_to_hass(hass)
    for user_input in (
        {CONF_SCAN_INTERVAL: 22, CONF_SOLAR_POWER_SENSOR: "sensor.solar"},
        {CONF_SCAN_INTERVAL: 22},
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"], user_input=user_input
        )
        assert entry.options == {**HISTORY_DEFAULTS, **user_input}


async def test_options_flow_refuses_our_own_sensor_as_solar_sensor(hass):
    """House power as its own solar sensor would grow at every update."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    house_power = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, "house_power", config_entry=entry
    )
    result = await hass.config_entries.options.async_init(entry.entry_id)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_SCAN_INTERVAL: 60,
                CONF_SOLAR_POWER_SENSOR: house_power.entity_id,
            },
        )


async def test_options_flow_refuses_interval_under_the_minimum(hass):
    """An update interval under 10 seconds cannot be saved."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={CONF_SCAN_INTERVAL: 9}
        )

    assert entry.options == {}


@pytest.mark.parametrize(
    ("data_interval", "options", "expected"),
    [
        pytest.param(120, {}, 120, id="data"),
        pytest.param(120, {CONF_SCAN_INTERVAL: 30}, 30, id="options-win"),
        pytest.param(None, {}, 60, id="default"),
    ],
)
async def test_options_form_shows_the_interval_in_use(
    hass, data_interval, options, expected
):
    """The form is filled in with the interval the integration polls with."""
    data = dict(MOCK_CONFIG)
    if data_interval:
        data[CONF_SCAN_INTERVAL] = data_interval
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=options, entry_id="test")
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    defaults = result["data_schema"]({})
    assert defaults[CONF_SCAN_INTERVAL] == expected


async def test_options_flow_keeps_app_login(hass):
    """Saving the options leaves the stored logins alone."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            **MOCK_CONFIG,
            CONF_APP_EMAIL: "app@example.com",
            CONF_APP_PASSWORD: "app_password",
        },
        entry_id="test",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_SCAN_INTERVAL: 22},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_APP_EMAIL] == "app@example.com"
    assert entry.data[CONF_APP_PASSWORD] == "app_password"


# Reauth (started by Home Assistant when the hub rejects the key) and
# reconfigure (started by the user from the integration's menu) ask for a new
# API key in the same way. Each case: (source, step, reason when it succeeds).
KEY_FLOWS = [
    pytest.param(
        config_entries.SOURCE_REAUTH, "reauth_confirm", "reauth_successful", id="reauth"
    ),
    pytest.param(
        config_entries.SOURCE_RECONFIGURE,
        "reconfigure_hub",
        "reconfigure_successful",
        id="reconfigure",
    ),
]


def _current_entry(data):
    """An entry at the current version, as it is after setup."""
    return MockConfigEntry(domain=DOMAIN, data=data, entry_id="test", minor_version=2)


async def _start_key_flow(hass, entry, source):
    """Start a flow that asks for a new API key for an entry."""
    # Home Assistant gives a reauth flow the entry's data; a reconfigure flow
    # gets none, and would take it as the form's input.
    data = entry.data if source == config_entries.SOURCE_REAUTH else None
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": source, "entry_id": entry.entry_id},
        data=data,
    )
    if source == config_entries.SOURCE_RECONFIGURE:
        # Reconfigure starts with a menu
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"next_step_id": "reconfigure_hub"}
        )
    return result


@pytest.mark.parametrize(("source", "step", "reason"), KEY_FLOWS)
async def test_new_key_flow_updates_api_key(hass, mock_myenergi, source, step, reason):
    """A new API key that works replaces the old one, and the hub serial stays."""
    entry = _current_entry(MOCK_CONFIG)
    entry.add_to_hass(hass)

    result = await _start_key_flow(hass, entry, source)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == step
    # The form names the hub, so the user knows which key to enter.
    placeholders = result["description_placeholders"]
    assert placeholders["username"] == MOCK_CONFIG[CONF_USERNAME]
    assert placeholders["docs_url"] == DOCS_URL

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_PASSWORD: "new_api_key"}
    )

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == reason
    assert entry.data[CONF_PASSWORD] == "new_api_key"
    assert entry.data[CONF_USERNAME] == MOCK_CONFIG[CONF_USERNAME]


@pytest.mark.parametrize(("source", "step", "reason"), KEY_FLOWS)
@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (WrongCredentials, "invalid_auth"),
        (TimeoutException, "timeout_connect"),
        (Exception, "unknown"),
    ],
)
async def test_new_key_flow_errors_keep_the_form_open(
    hass, source, step, reason, exception, error
):
    """A key that fails shows the error and leaves the stored key alone."""
    entry = _current_entry(MOCK_CONFIG)
    entry.add_to_hass(hass)
    result = await _start_key_flow(hass, entry, source)

    with patch("pymyenergi.connection.Connection.get", side_effect=exception):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: "wrong_api_key"}
        )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == step
    assert result["errors"] == {"base": error}
    assert entry.data[CONF_PASSWORD] == MOCK_CONFIG[CONF_PASSWORD]


@pytest.mark.parametrize(("source", "step", "reason"), KEY_FLOWS)
async def test_new_key_flow_ignores_a_stale_app_login(
    hass, mock_myenergi, source, step, reason
):
    """A new API key works even when the stored app login no longer does.

    The key is checked without the app login, which is kept as it was.
    """
    data = {
        **MOCK_CONFIG,
        CONF_APP_EMAIL: "app@example.com",
        CONF_APP_PASSWORD: "stale_app_password",
    }
    entry = _current_entry(data)
    entry.add_to_hass(hass)
    result = await _start_key_flow(hass, entry, source)

    # Checking the app login would fail, and no test may reach the Cognito service.
    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock(side_effect=Exception)
        connection.return_value.get = AsyncMock(side_effect=mock_myenergi.answer)
        connection.return_value.trpc_get = AsyncMock(return_value={})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: "new_api_key"}
        )

    assert result["reason"] == reason
    # The connection was made with the hub login only.
    connection.assert_called_once_with(
        MOCK_CONFIG[CONF_USERNAME], "new_api_key", "", "", 20, ANY
    )
    assert entry.data == {**data, CONF_PASSWORD: "new_api_key"}


async def _start_app_reconfigure(hass, data):
    """Open Reconfigure > myenergi app login for an entry with this data."""
    entry = _current_entry(data)
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["type"] == data_entry_flow.FlowResultType.MENU
    assert result["menu_options"] == [
        "reconfigure_hub",
        "reconfigure_app",
        "reconfigure_replace",
    ]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"next_step_id": "reconfigure_app"}
    )
    assert result["step_id"] == "reconfigure_app"
    return entry, result


def _suggested_values(result):
    """What the form shows filled in."""
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }


async def test_reconfigure_adds_the_app_login(hass, mock_myenergi):
    """An app login added later is checked and stored next to the hub login."""
    entry, result = await _start_app_reconfigure(hass, MOCK_CONFIG)

    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock()
        result = await _submit_app_login(hass, result, APP_INPUT)

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == MOCK_APP_CONFIG


async def test_reconfigure_removes_the_app_login(hass, mock_myenergi):
    """Clearing both fields removes the app login and keeps the hub login."""
    entry, result = await _start_app_reconfigure(hass, MOCK_APP_CONFIG)
    # The email is filled in; the password is never sent back to the browser.
    assert _suggested_values(result) == {
        CONF_APP_EMAIL: MOCK_APP_CONFIG[CONF_APP_EMAIL]
    }

    result = await _submit_app_login(hass, result, {})

    assert result["reason"] == "reconfigure_successful"
    assert entry.data == MOCK_CONFIG


@pytest.mark.parametrize(
    ("user_input", "error"),
    [
        pytest.param(
            {CONF_APP_EMAIL: "me@example.com"}, "app_incomplete", id="no-password"
        ),
        pytest.param(APP_INPUT, "app_auth", id="refused"),
    ],
)
async def test_reconfigure_app_error_keeps_the_stored_login(
    hass, mock_myenergi, user_input, error
):
    """An app login that cannot be used shows why and changes nothing."""
    entry, result = await _start_app_reconfigure(hass, MOCK_APP_CONFIG)

    with patch("pymyenergi.connection.Cognito") as cognito:
        cognito.return_value.authenticate.side_effect = _cognito_error(
            "NotAuthorizedException"
        )
        result = await _submit_app_login(hass, result, user_input)

    assert result["step_id"] == "reconfigure_app"
    assert result["errors"] == {"base": error}
    assert entry.data == MOCK_APP_CONFIG
    # What was typed stays filled in, except the password
    assert _suggested_values(result) == {CONF_APP_EMAIL: user_input[CONF_APP_EMAIL]}


async def test_update_interval_has_help_text(hass):
    """Every option tells the user what it does."""
    translations = await async_get_translations(hass, "en", "options", [DOMAIN])

    prefix = f"component.{DOMAIN}.options.step.user.data_description."
    assert translations[f"{prefix}scan_interval"]
    assert translations[f"{prefix}solar_power_sensor"]


async def test_options_flow_sets_the_history_interval(hass):
    """The totals interval and the faster reads can be chosen."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    user_input = {
        CONF_SCAN_INTERVAL: 60,
        CONF_HISTORY_INTERVAL: 15,
        CONF_FAST_HISTORY: False,
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=user_input
    )

    assert entry.options == user_input


@pytest.mark.parametrize("minutes", [0, 16])
async def test_options_flow_refuses_a_history_interval_out_of_range(hass, minutes):
    """The totals are read every 1 to 15 minutes."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={CONF_SCAN_INTERVAL: 60, CONF_HISTORY_INTERVAL: minutes},
        )


async def test_options_flow_sets_and_clears_the_solar_energy_sensor(hass):
    """The solar energy sensor is optional, and emptying the field removes it."""
    hass.states.async_set("sensor.roof", "5", {"state_class": "total_increasing"})
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    for user_input in (
        {CONF_SCAN_INTERVAL: 22, CONF_SOLAR_ENERGY_SENSOR: "sensor.roof"},
        {CONF_SCAN_INTERVAL: 22},
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"], user_input=user_input
        )
        assert entry.options == {**HISTORY_DEFAULTS, **user_input}


async def test_options_flow_refuses_a_solar_energy_sensor_without_statistics(hass):
    """Today's solar energy is read from statistics, so the sensor needs them."""
    hass.states.async_set("sensor.roof", "5")
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_SCAN_INTERVAL: 60, CONF_SOLAR_ENERGY_SENSOR: "sensor.roof"},
    )

    assert result["errors"] == {CONF_SOLAR_ENERGY_SENSOR: "no_statistics"}


async def test_options_flow_keeps_what_was_typed_after_an_error(hass):
    """The form that shows an error again does not undo the other fields."""
    hass.states.async_set("sensor.roof", "5")
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    typed = {
        CONF_SCAN_INTERVAL: 120,
        CONF_HISTORY_INTERVAL: 10,
        CONF_FAST_HISTORY: False,
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={**typed, CONF_SOLAR_ENERGY_SENSOR: "sensor.roof"},
    )

    defaults = {
        str(key): key.default()
        for key in result["data_schema"].schema
        if str(key) in typed
    }
    assert defaults == typed
