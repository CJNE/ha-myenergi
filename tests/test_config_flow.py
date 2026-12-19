"""Test myenergi config flow."""

from unittest.mock import AsyncMock
from unittest.mock import patch

import pytest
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


# This fixture bypasses the actual setup of the integration
# since we only want to test the config flow. We test the
# actual functionality of the integration in other test modules.
@pytest.fixture(autouse=True)
def bypass_setup_fixture():
    """Prevent setup."""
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


# Here we simiulate a successful config flow from the backend.
# Note that we use the `mock_myenergi` fixture here because
# we want the config flow validation to succeed during the test.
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
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=config
        )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    connection.return_value.discoverLocations.assert_awaited_once()


# In this case, we want to simulate a failure during the config flow.
# We use the `error_on_get_data` mock instead of `mock_myenergi`
# (note the function parameters) to raise an Exception during
# validation of the input config.
async def test_failed_config_flow(hass, error_on_get_data):
    """Test a failed config flow due to credential validation failure."""

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "connection"}


# In this case, we want to simulate a failure during the config flow.
# We use the `error_on_get_data` mock instead of `mock_myenergi`
# (note the function parameters) to raise an Exception during
# validation of the input config.
async def test_failed_auth_config_flow(hass, auth_error_on_get_data):
    """Test a failed config flow due to credential validation failure."""

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "auth"}


# In this case, we want to simulate a failure during the config flow.
# We use the `error_on_get_data` mock instead of `mock_myenergi`
# (note the function parameters) to raise an Exception during
# validation of the input config.
async def test_failed_timeout_config_flow(hass, timeout_error_on_get_data):
    """Test a failed config flow due to credential validation failure."""

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": "connection_timeout"}


# Our config flow also has an options flow, so we must test it as well.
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


# The reauth flow asks for a new API key when the hub rejects the old one.
async def _start_reauth(hass, entry):
    """Start the reauth flow for an entry, as Home Assistant does."""
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )


async def test_reauth_flow_updates_api_key(hass, mock_myenergi):
    """A new API key that works replaces the old one, and the hub serial stays."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)

    result = await _start_reauth(hass, entry)

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    # The form names the hub, so the user knows which key to enter.
    placeholders = result["description_placeholders"]
    assert placeholders["username"] == MOCK_CONFIG[CONF_USERNAME]
    assert placeholders["docs_url"] == DOCS_URL

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_PASSWORD: "new_api_key"}
    )

    assert result["type"] == data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new_api_key"
    assert entry.data[CONF_USERNAME] == MOCK_CONFIG[CONF_USERNAME]


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (WrongCredentials, "auth"),
        (TimeoutException, "connection_timeout"),
        (Exception, "connection"),
    ],
)
async def test_reauth_flow_errors_keep_the_form_open(hass, exception, error):
    """A key that fails shows the error and leaves the stored key alone."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    result = await _start_reauth(hass, entry)

    with patch("pymyenergi.client.MyenergiClient.refresh", side_effect=exception):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: "wrong_api_key"}
        )

    assert result["type"] == data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": error}
    assert entry.data[CONF_PASSWORD] == MOCK_CONFIG[CONF_PASSWORD]


async def test_reauth_flow_ignores_a_stale_app_login(hass, mock_myenergi):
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
    result = await _start_reauth(hass, entry)

    # Checking the app login would fail, and no test may reach the Cognito service.
    with patch("custom_components.myenergi.config_flow.Connection") as connection:
        connection.return_value.discoverLocations = AsyncMock(side_effect=Exception)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PASSWORD: "new_api_key"}
        )

    assert result["reason"] == "reauth_successful"
    # The connection was made with the hub login only.
    connection.assert_called_once_with(
        MOCK_CONFIG[CONF_USERNAME], "new_api_key", "", ""
    )
    assert entry.data == {**data, CONF_PASSWORD: "new_api_key"}
