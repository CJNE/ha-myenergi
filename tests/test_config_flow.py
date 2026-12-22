"""Test myenergi config flow."""

from unittest.mock import ANY
from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from botocore.exceptions import EndpointConnectionError
from homeassistant import config_entries
from homeassistant import data_entry_flow
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_PASSWORD
from custom_components.myenergi.const import CONF_SCAN_INTERVAL
from custom_components.myenergi.const import CONF_USERNAME
from custom_components.myenergi.const import DOCS_URL
from custom_components.myenergi.const import DOMAIN

from . import MockConfigEntry
from .const import MOCK_CONFIG


@pytest.fixture(autouse=True)
def bypass_setup_fixture():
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


async def test_successful_config_flow(hass, mock_myenergi):
    """Test a successful config flow."""
    # Initialize a config flow
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    # Check that the config flow shows the user form as the first step
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"
    # Translations may not contain URLs (Hassfest rule), so the help link is
    # passed in as a placeholder.
    assert result["description_placeholders"] == {"docs_url": DOCS_URL}

    # If a user were to enter `test_username` for username and `test_password`
    # for password, it would result in this function call
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    # Check that the config flow is complete and a new entry is created with
    # the input data
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Site"
    assert result["data"] == MOCK_CONFIG
    assert result["result"]


async def test_config_flow_checks_the_app_login(hass, mock_myenergi):
    """The setup form checks the app login when one is entered."""
    config = {
        **MOCK_CONFIG,
        CONF_APP_EMAIL: "app@example.com",
        CONF_APP_PASSWORD: "app_password",
    }
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    # The app login is checked against the Cognito service; keep it offline.
    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock()
        connection.return_value.trpc_get = AsyncMock(return_value={})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=config
        )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    connection.return_value.discoverLocations.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        pytest.param(Exception, "connection", id="unexpected-error"),
        pytest.param(WrongCredentials, "auth", id="wrong-credentials"),
        pytest.param(TimeoutException, "connection_timeout", id="timeout"),
    ],
)
async def test_failed_config_flow(hass, mock_myenergi, error, reason):
    """The form shows the reason when the cloud check of the credentials fails."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=error):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=MOCK_CONFIG
        )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": reason}


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("NotAuthorizedException", id="wrong-password"),
        pytest.param("UserNotFoundException", id="wrong-email"),
    ],
)
async def test_wrong_app_login_shows_auth_error_without_traceback(
    hass, mock_myenergi, caplog, code
):
    """A refused app email or password shows the "auth" error and logs no traceback.

    Cognito answers NotAuthorizedException for a wrong password and
    UserNotFoundException for an unknown email. Both are the user's typo, not a
    connection problem or a bug to log.
    """
    refused = ClientError(
        {"Error": {"Code": code, "Message": "Refused"}}, "InitiateAuth"
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    # Fake the whole Cognito class: creating one fetches signing keys online.
    with patch("pymyenergi.connection.Cognito") as cognito:
        cognito.return_value.authenticate.side_effect = refused
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                **MOCK_CONFIG,
                CONF_APP_EMAIL: "me@example.com",
                CONF_APP_PASSWORD: "wrong",
            },
        )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "auth"}
    assert "Traceback" not in caplog.text


async def test_other_app_login_client_error_shows_connection_error(hass, mock_myenergi):
    """A Cognito error that is not a refused password still shows "connection"."""
    broken = ClientError(
        {"Error": {"Code": "InternalErrorException", "Message": "Oops"}},
        "InitiateAuth",
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    # Fake the whole Cognito class: creating one fetches signing keys online.
    with patch("pymyenergi.connection.Cognito") as cognito:
        cognito.return_value.authenticate.side_effect = broken
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=APP_LOGIN_CONFIG
        )

    assert result["errors"] == {"base": "connection"}


async def test_config_flow_sets_unique_id_from_hub_serial(hass, mock_myenergi):
    """The new entry's unique_id is the hub serial."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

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

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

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

    # Enter some fake data into the form
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_SCAN_INTERVAL: 22},
    )

    # Verify that the flow finishes
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY

    # Verify that the options were updated
    assert entry.options == {CONF_SCAN_INTERVAL: 22}


async def test_options_flow_keeps_app_login(hass):
    """Saving the options form without retyping keeps the stored app login."""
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
    # Submit only the scan interval, so the form falls back to its defaults
    # for the app login, as when the user saves without touching those fields.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_SCAN_INTERVAL: 22},
    )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_APP_EMAIL] == "app@example.com"
    assert entry.data[CONF_APP_PASSWORD] == "app_password"


APP_LOGIN_CONFIG = {
    **MOCK_CONFIG,
    CONF_APP_EMAIL: "me@example.com",
    CONF_APP_PASSWORD: "pw",
}


@pytest.mark.parametrize(
    ("failing_step", "error"),
    [
        pytest.param(
            (
                "pymyenergi.connection.Cognito",
                EndpointConnectionError(endpoint_url="x"),
            ),
            "connection",
            id="app-login-no-internet",
        ),
        pytest.param(
            ("pymyenergi.connection.Connection.discoverLocations", TimeoutException()),
            "connection_timeout",
            id="location-timeout",
        ),
        pytest.param(
            ("pymyenergi.connection.Connection.discoverLocations", WrongCredentials()),
            "auth",
            id="location-refused",
        ),
        pytest.param(
            ("pymyenergi.client.MyenergiClient.refresh", TimeoutException()),
            "connection_timeout",
            id="hub-timeout",
        ),
    ],
)
async def test_config_flow_error_then_retry(hass, mock_myenergi, failing_step, error):
    """A failed app login or cloud check shows an error, and submitting again works.

    The form stays open after the error, so the user can try again once the
    cause is gone, and the entry is then created with what they entered.
    """
    target, exception = failing_step
    with (
        patch("pymyenergi.connection.Cognito"),
        patch("pymyenergi.connection.Connection.discoverLocations"),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with patch(target, side_effect=exception):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], user_input=APP_LOGIN_CONFIG
            )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "user"
        assert result["errors"] == {"base": error}

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=APP_LOGIN_CONFIG
        )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"] == APP_LOGIN_CONFIG


# Reauth (started by Home Assistant when the hub rejects the key) and
# reconfigure (started by the user from the integration's menu) ask for a new
# API key in the same way. Each case: (source, step, reason when it succeeds).
KEY_FLOWS = [
    pytest.param(
        config_entries.SOURCE_REAUTH, "reauth_confirm", "reauth_successful", id="reauth"
    ),
    pytest.param(
        config_entries.SOURCE_RECONFIGURE,
        "reconfigure",
        "reconfigure_successful",
        id="reconfigure",
    ),
]


async def _start_key_flow(hass, entry, source):
    """Start a flow that asks for a new API key for an entry."""
    # Home Assistant gives a reauth flow the entry's data; a reconfigure flow
    # gets none, and would take it as the form's input.
    data = entry.data if source == config_entries.SOURCE_REAUTH else None
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": source, "entry_id": entry.entry_id},
        data=data,
    )


@pytest.mark.parametrize(("source", "step", "reason"), KEY_FLOWS)
async def test_new_key_flow_updates_api_key(hass, mock_myenergi, source, step, reason):
    """A new API key that works replaces the old one, and the hub serial stays."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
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
        (WrongCredentials, "auth"),
        (TimeoutException, "connection_timeout"),
        (Exception, "connection"),
    ],
)
async def test_new_key_flow_errors_keep_the_form_open(
    hass, source, step, reason, exception, error
):
    """A key that fails shows the error and leaves the stored key alone."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await _start_key_flow(hass, entry, source)

    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=exception):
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
    entry = MockConfigEntry(domain=DOMAIN, data=data, entry_id="test")
    entry.add_to_hass(hass)
    result = await _start_key_flow(hass, entry, source)

    # Checking the app login would fail, and no test may reach the Cognito service.
    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock(side_effect=Exception)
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
