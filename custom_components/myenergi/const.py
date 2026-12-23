"""Constants for myenergi."""

# Base component constants
NAME = "myenergi"
DOMAIN = "myenergi"
DOMAIN_DATA = f"{DOMAIN}_data"
VERSION = "0.0.30"

ATTRIBUTION = "Data provided by myenergi"
DOCS_URL = "https://github.com/CJNE/ha-myenergi#configuration"
ISSUE_URL = "https://github.com/CJNE/ha-myenergi/issues"

# Icons
ICON = "mdi:format-quote-close"

# Platforms
SENSOR = "sensor"
BINARY_SENSOR = "binary_sensor"
SELECT = "select"
NUMBER = "number"
SWITCH = "switch"
PLATFORMS = [SENSOR, BINARY_SENSOR, SELECT, NUMBER, SWITCH]


# Configuration and options
CONF_SCAN_INTERVAL = "scan_interval"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_APP_EMAIL = "app_email"
CONF_APP_PASSWORD = "app_password"
# Tells a re-authentication flow that the app login failed, not the API key
REAUTH_APP_LOGIN = "app_login_refused"
CONF_PRICE_UNIT = "price_unit"
# The unit of the tariff's currency: pence or cents, or pounds, euros, ...
PRICE_UNIT_CENTS = "cents"
PRICE_UNIT_MAIN = "main"

# Defaults
DEFAULT_NAME = DOMAIN


STARTUP_MESSAGE = f"""
-------------------------------------------------------------------
{NAME}
Version: {VERSION}
This is a custom integration!
If you have any issues with this you need to open an issue here:
{ISSUE_URL}
-------------------------------------------------------------------
"""
