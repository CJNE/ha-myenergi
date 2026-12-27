"""Constants for myenergi."""

# Base component constants
DOMAIN = "myenergi"

DOCS_URL = "https://github.com/CJNE/ha-myenergi#configuration"

# Platforms
SENSOR = "sensor"
BINARY_SENSOR = "binary_sensor"
SELECT = "select"
NUMBER = "number"
SWITCH = "switch"
BUTTON = "button"
PLATFORMS = [SENSOR, BINARY_SENSOR, SELECT, NUMBER, SWITCH, BUTTON]


# Configuration and options
CONF_SCAN_INTERVAL = "scan_interval"
# Minutes between reads of today's energy totals
CONF_HISTORY_INTERVAL = "history_interval"
# Read the totals every minute while a device uses or gives energy
CONF_FAST_HISTORY = "fast_history_when_busy"
# Solar power from another integration, only used for the house sensors
CONF_SOLAR_POWER_SENSOR = "solar_power_sensor"
# Its energy, for the energy balance of House energy
CONF_SOLAR_ENERGY_SENSOR = "solar_energy_sensor"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_APP_EMAIL = "app_email"
CONF_APP_PASSWORD = "app_password"
# Tells a re-authentication flow that the app login failed, not the API key
REAUTH_APP_LOGIN = "app_login_refused"

# A Libbi reports its full battery size (mbc), 5.1 kWh per module. The myenergi
# datasheet gives 4.6 kWh usable per module, and the app shows the charge target
# as a percentage of that.
LIBBI_USABLE_CAPACITY_FACTOR = 92 / 102
