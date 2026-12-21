"""Constants for myenergi tests."""

from custom_components.myenergi.const import CONF_APP_EMAIL
from custom_components.myenergi.const import CONF_APP_PASSWORD
from custom_components.myenergi.const import CONF_PASSWORD
from custom_components.myenergi.const import CONF_USERNAME

MOCK_CONFIG = {
    CONF_USERNAME: "test_username",
    CONF_PASSWORD: "test_password",
    CONF_APP_EMAIL: "",
    CONF_APP_PASSWORD: "",
}

# The same login with the app login added, which turns on the account tariff.
MOCK_APP_CONFIG = {
    **MOCK_CONFIG,
    CONF_APP_EMAIL: "me@example.com",
    CONF_APP_PASSWORD: "pw",
}
