"""Adds config flow for myenergi."""

import logging

import httpx
import voluptuous as vol
from botocore.exceptions import BotoCoreError
from botocore.exceptions import ClientError
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.selector import NumberSelector
from homeassistant.helpers.selector import NumberSelectorConfig
from homeassistant.helpers.selector import SelectSelector
from homeassistant.helpers.selector import SelectSelectorConfig
from homeassistant.helpers.selector import TextSelector
from homeassistant.helpers.selector import TextSelectorConfig
from homeassistant.helpers.selector import TextSelectorType
from pymyenergi.client import MyenergiClient
from pymyenergi.connection import Connection
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import WrongCredentials

from .const import CONF_APP_EMAIL
from .const import CONF_APP_PASSWORD
from .const import CONF_PASSWORD
from .const import CONF_PRICE_UNIT
from .const import CONF_SCAN_INTERVAL
from .const import CONF_USERNAME
from .const import DOCS_URL
from .const import DOMAIN
from .const import PRICE_UNIT_CENTS
from .const import PRICE_UNIT_MAIN
from .const import REAUTH_APP_LOGIN
from .coordinator import MIN_SCAN_INTERVAL
from .coordinator import SCAN_INTERVAL

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER: logging.Logger = logging.getLogger(__package__)

# Cognito error codes that mean the app login itself needs the user's attention
APP_LOGIN_REFUSED = (
    "NotAuthorizedException",
    "PasswordResetRequiredException",
    "UserNotConfirmedException",
    "UserNotFoundException",
)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))

HUB_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
APP_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_APP_EMAIL): EMAIL_SELECTOR,
        vol.Optional(CONF_APP_PASSWORD): PASSWORD_SELECTOR,
    }
)


class MyenergiFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for myenergi."""

    VERSION = 1
    MINOR_VERSION = 3

    def __init__(self):
        """Initialize."""
        self._hub_data = {}
        self._title = ""

    async def async_step_user(self, user_input=None):
        """Ask for the hub serial number and API key."""
        errors = {}

        if user_input is not None:
            # The hub serial identifies the account. Entries made before unique
            # ids existed get one when they are next loaded; until then (a
            # disabled entry, for example) compare their stored serial as well.
            hub_serial = user_input[CONF_USERNAME]
            for entry in self._async_current_entries():
                if entry.data.get(CONF_USERNAME) == hub_serial:
                    return self.async_abort(reason="already_configured")
            await self.async_set_unique_id(hub_serial)
            self._abort_if_unique_id_configured()

            error, client = await self._test_hub_login(
                hub_serial, user_input[CONF_PASSWORD]
            )
            if not error:
                self._hub_data = user_input
                self._title = client.site_name
                return await self.async_step_app()
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            description_placeholders={"docs_url": DOCS_URL},
            data_schema=self.add_suggested_values_to_schema(HUB_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_app(self, user_input=None):
        """Ask for the optional app login. Leaving both fields empty skips it."""
        errors = {}

        if user_input is not None:
            app_email = user_input.get(CONF_APP_EMAIL, "")
            app_password = user_input.get(CONF_APP_PASSWORD, "")
            error = await self._check_app_login(self._hub_data, app_email, app_password)
            if not error:
                return self.async_create_entry(
                    title=self._title,
                    data={
                        **self._hub_data,
                        CONF_APP_EMAIL: app_email,
                        CONF_APP_PASSWORD: app_password,
                    },
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="app",
            data_schema=self.add_suggested_values_to_schema(APP_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data):
        """Ask for the login that myenergi rejected: the API key or the app login."""
        if entry_data.get(REAUTH_APP_LOGIN):
            return await self.async_step_reauth_app()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for a new API key after the hub rejected the old one."""
        return await self._async_step_new_api_key(
            self._get_reauth_entry(), "reauth_confirm", user_input
        )

    async def async_step_reauth_app(self, user_input=None):
        """Ask for the app password again. Clearing both fields removes the login."""
        return await self._async_step_app_login(
            self._get_reauth_entry(), "reauth_app", user_input
        )

    async def async_step_reconfigure(self, user_input=None):
        """Let the user choose which login to change, from the integration's menu."""
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=[
                "reconfigure_hub",
                "reconfigure_app",
                "reconfigure_replace",
            ],
        )

    async def async_step_reconfigure_hub(self, user_input=None):
        """Let the user replace the API key."""
        return await self._async_step_new_api_key(
            self._get_reconfigure_entry(), "reconfigure_hub", user_input
        )

    async def async_step_reconfigure_app(self, user_input=None):
        """Let the user add, change or remove the app login."""
        return await self._async_step_app_login(
            self._get_reconfigure_entry(), "reconfigure_app", user_input
        )

    async def _async_step_app_login(self, entry, step_id, user_input):
        """Check what was typed for the app login, and store it."""
        errors = {}

        if user_input is not None:
            app_email = user_input.get(CONF_APP_EMAIL, "")
            app_password = user_input.get(CONF_APP_PASSWORD, "")
            error = await self._check_app_login(entry.data, app_email, app_password)
            if not error:
                return self._update_and_reload(
                    entry,
                    {CONF_APP_EMAIL: app_email, CONF_APP_PASSWORD: app_password},
                )
            errors["base"] = error

        # Fill in the email only: a password, stored or typed, is never sent back
        typed = entry.data if user_input is None else user_input
        suggested = {CONF_APP_EMAIL: typed.get(CONF_APP_EMAIL, "")}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(APP_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reconfigure_replace(self, user_input=None):
        """Move the entry to a new hub or gateway of the same myenergi system."""
        entry = self._get_reconfigure_entry()
        errors = {}

        if user_input is not None:
            new_serial = user_input[CONF_USERNAME]
            for other in self._async_current_entries():
                if other.entry_id == entry.entry_id:
                    continue
                if other.data.get(CONF_USERNAME) == new_serial:
                    return self.async_abort(reason="already_configured")

            error, client = await self._test_hub_login(
                new_serial, user_input[CONF_PASSWORD]
            )
            if not error and not await self._shares_a_device(entry, client):
                error = "no_known_devices"
            if not error:
                self._move_hub_entities(entry, new_serial)
                return self._update_and_reload(entry, user_input, new_serial)
            errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure_replace",
            data_schema=self.add_suggested_values_to_schema(HUB_SCHEMA, user_input),
            errors=errors,
        )

    async def _shares_a_device(self, entry, client):
        """Whether the new login sees a device this entry already has."""
        old_serial = entry.data[CONF_USERNAME]
        known = {
            str(identifier)
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), entry.entry_id
            )
            for domain, identifier in device.identifiers
            # The hub device has the old serial as text; other devices have numbers
            if domain == DOMAIN and identifier != old_serial
        }
        devices = await client.get_devices("all", False)
        return any(str(device.serial_number) in known for device in devices)

    @callback
    def _move_hub_entities(self, entry, new_serial):
        """Carry the hub device and its entities over to the new hub serial."""
        old_serial = entry.data[CONF_USERNAME]
        # Only these unique ids contain the hub serial
        hub_prefix = f"{entry.entry_id}-hub-{old_serial}-"
        tariff_ids = {
            f"{entry.entry_id}-{old_serial}-{key}"
            for key in ("energy_supplier", "energy_tariff", "import_price")
        }
        entities = er.async_get(self.hass)
        for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
            unique_id = entity.unique_id
            if unique_id.startswith(hub_prefix) or unique_id in tariff_ids:
                entities.async_update_entity(
                    entity.entity_id,
                    new_unique_id=unique_id.replace(old_serial, new_serial, 1),
                )

        devices = dr.async_get(self.hass)
        hub = devices.async_get_device(identifiers={(DOMAIN, old_serial)})
        if hub:
            devices.async_update_device(hub.id, new_identifiers={(DOMAIN, new_serial)})

    @callback
    def _update_and_reload(self, entry, data_updates, unique_id=None):
        """Store a changed login, reload the entry once and end the flow."""
        # Look before saving: the listener starts at once and unloading drops it.
        reloads_itself = bool(entry.update_listeners)
        changed = self.hass.config_entries.async_update_entry(
            entry,
            unique_id=unique_id or entry.unique_id,
            data={**entry.data, **data_updates},
        )
        # A loaded entry reloads itself on a change (async_reload_entry). One that
        # failed to set up, or got the same login again, needs it asked for.
        if not (changed and reloads_itself):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        reason = "reauth_successful"
        if self.source == config_entries.SOURCE_RECONFIGURE:
            reason = "reconfigure_successful"
        return self.async_abort(reason=reason)

    async def _check_app_login(self, hub_data, app_email, app_password):
        """Check what was typed for the app login. Both empty means no app login."""
        if app_email and app_password:
            return await self._test_app_login(hub_data, app_email, app_password)
        if app_email or app_password:
            return "app_incomplete"
        return None

    async def _async_step_new_api_key(self, entry, step_id, user_input):
        """Ask for an API key, check it, and replace the stored one."""
        errors = {}

        if user_input is not None:
            # Only the hub login is checked. A stale app login must not stop a
            # working API key from being saved.
            error, _ = await self._test_hub_login(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if not error:
                return self._update_and_reload(
                    entry, {CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id=step_id,
            description_placeholders={
                "username": entry.data[CONF_USERNAME],
                "docs_url": DOCS_URL,
            },
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return MyenergiOptionsFlowHandler()

    async def _connect(self, username, password, app_email="", app_password=""):
        """Create a connection. With an app login this signs in, which blocks."""
        return await self.hass.async_add_executor_job(
            Connection,
            username,
            password,
            app_password,
            app_email,
            20,
            get_async_client(self.hass),
        )

    async def _test_hub_login(self, username, password):
        """Read the hub. Return (error key, None) or (None, client)."""
        try:
            client = MyenergiClient(await self._connect(username, password))
            await client.refresh()
        except WrongCredentials:
            return "invalid_auth", None
        except TimeoutException:
            return "timeout_connect", None
        except (MyenergiException, httpx.HTTPError) as ex:
            _LOGGER.debug("Cannot connect to myenergi: %s", ex)
            return "cannot_connect", None
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected error while checking the hub login")
            return "unknown", None
        return None, client

    async def _test_app_login(self, hub_data, app_email, app_password):
        """Sign in to the app API. Return an error key, or None."""
        try:
            conn = await self._connect(
                hub_data[CONF_USERNAME],
                hub_data[CONF_PASSWORD],
                app_email,
                app_password,
            )
            await conn.discoverLocations()
        except WrongCredentials:
            return "app_auth"
        except TimeoutException:
            return "timeout_connect"
        except (MyenergiException, BotoCoreError, httpx.HTTPError) as ex:
            # pymyenergi wraps Cognito errors; some still mean the login is refused
            cause = ex.__cause__
            if (
                isinstance(cause, ClientError)
                and cause.response.get("Error", {}).get("Code") in APP_LOGIN_REFUSED
            ):
                return "app_auth"
            _LOGGER.debug("Cannot connect to the myenergi app login: %s", ex)
            return "cannot_connect"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected error while checking the app login")
            return "unknown"
        return None


class MyenergiOptionsFlowHandler(config_entries.OptionsFlow):
    """Config flow options handler for myenergi."""

    async def async_step_init(self, user_input=None):  # pylint: disable=unused-argument
        """Manage the options."""
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        """Ask for the update interval. Logins are changed under Reconfigure."""
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options, **user_input}
            )

        min_interval = MIN_SCAN_INTERVAL.total_seconds()
        # Very old entries have the interval in data, as the coordinator reads it
        scan_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self.config_entry.data.get(
                CONF_SCAN_INTERVAL, SCAN_INTERVAL.total_seconds()
            ),
        )
        price_unit = self.config_entry.options.get(CONF_PRICE_UNIT, PRICE_UNIT_CENTS)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=scan_interval
                    ): NumberSelector(
                        NumberSelectorConfig(min=min_interval, max=300, step=1),
                    ),
                    vol.Required(CONF_PRICE_UNIT, default=price_unit): SelectSelector(
                        SelectSelectorConfig(
                            options=[PRICE_UNIT_CENTS, PRICE_UNIT_MAIN],
                            translation_key="price_unit",
                        )
                    ),
                }
            ),
        )
