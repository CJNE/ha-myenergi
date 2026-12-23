"""MyenergiEntity class"""

import logging
from collections.abc import Awaitable
from collections.abc import Callable
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pymyenergi.eddi import BOOST_TARGETS
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException

from .command_watch import CommandWatch
from .const import DOMAIN

_LOGGER: logging.Logger = logging.getLogger(__package__)


def cannot_run(key: str, **placeholders: str) -> ServiceValidationError:
    """Return the error for an action that cannot work as asked."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


class MyenergiEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, device, config_entry, meta=None):
        super().__init__(coordinator)
        self.device = device
        self.coordinator = coordinator
        self.config_entry = config_entry
        if meta is None:
            self.meta = {"attrs": {}}
        else:
            self.meta = meta
            if self.meta.get("category", None) is not None:
                self.meta["category"] = EntityCategory(self.meta["category"])

    #    async def async_added_to_hass(self):
    #        """Run when about to be added to hass."""
    #        async_dispatcher_connect(
    #            # The Hass Object
    #            self.hass,
    #            # The Signal to listen for.
    #            # Try to make it unique per entity instance
    #            # so include something like entity_id
    #            # or other unique data from the service call
    #            self.entity_id,
    #            # Function handle to call when signal is received
    #            self.libbi_set_charge_target
    #        )
    #        _LOGGER.debug("registered signal with HA")
    #
    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.device.serial_number)},
            "name": self.device.name,
            "model": self.device.kind.capitalize(),
            "manufacturer": "myenergi",
            "sw_version": self.device.firmware_version,
        }

    @property
    def entity_category(self):
        return self.meta.get("category") or super().entity_category

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            "integration": DOMAIN,
        }
        return {**attrs, **self.meta["attrs"]}

    async def send_command(
        self,
        command: Awaitable[Any],
        ignored: str | None = None,
        *,
        setting: str,
        requested: object = None,
        reported: Callable[[], object] | None = None,
        hub_command: bool = True,
    ) -> None:
        """Send a command to the myenergi cloud, then poll to show the result.

        A failed command raises a readable error.

        pymyenergi returns False when it did not send a command; `ignored` is the
        error to show then. `reported` reads the `requested` value from the polled
        data; leave it out when nothing there shows the result. `hub_command` is
        False for commands that go through the app API.
        """
        watch = CommandWatch(self.device, setting, requested, reported, hub_command)
        try:
            result = await command
        except TimeoutException as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_timeout"
            ) from err
        except MyenergiException as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"reason": err.message or type(err).__name__},
            ) from err
        if result is False and ignored:
            raise cannot_run(ignored)
        self.coordinator.command_watches.async_add(watch)
        if reported:
            self.coordinator.async_refresh_after_command(
                self.unique_id, lambda: reported() == requested
            )
        else:
            self.coordinator.async_refresh_after_command(object(), lambda: False)

    def _device_command(self, name: str):
        """Return the device's command; the action may target another kind of device."""
        command = getattr(self.device, name, None)
        if command is None:
            raise cannot_run("not_supported")
        return command

    async def start_boost(self, amount: float) -> None:
        """Start boost."""
        _LOGGER.debug("Start boost called, amount %s", amount)
        start = self._device_command("start_boost")
        await self.send_command(
            start(amount), ignored="boost_needs_eco", setting="boost"
        )
        self.async_write_ha_state()

    async def start_eddi_boost(self, target: str, time: float) -> None:
        """Start eddi boost."""
        _LOGGER.debug("Start eddi boost called, time %s target %s", time, target)
        boost = self._device_command("manual_boost")
        if target.lower().replace(" ", "") not in BOOST_TARGETS:
            raise cannot_run("unknown_boost_target", target=target)
        await self.send_command(boost(target, time), setting="boost")
        self.async_write_ha_state()

    async def start_smart_boost(self, amount: float, when: str) -> None:
        """Start smart boost."""
        _LOGGER.debug("Start smart boost called, amount %s when %s", amount, when)
        start = self._device_command("start_smart_boost")
        when = when.replace(":", "")[:4]
        await self.send_command(start(amount, when), setting="smart boost")
        self.async_write_ha_state()

    async def stop_boost(self) -> None:
        """Stop boost."""
        _LOGGER.debug("Stop boost called")
        await self.send_command(
            self._device_command("stop_boost")(), setting="stop boost"
        )
        self.async_write_ha_state()

    async def unlock(self) -> None:
        """Unlock."""
        _LOGGER.debug("unlock called")
        await self.send_command(self._device_command("unlock")(), setting="unlock")

    async def libbi_set_charge_target(self, chargetarget: float) -> None:
        """Set libbi charge target."""
        _LOGGER.debug("Setting libbi charge target to %s Wh", chargetarget)
        set_target = self._device_command("set_charge_target")
        await self.send_command(
            set_target(chargetarget),
            ignored="needs_app_login",
            setting="charge target",
            hub_command=False,
        )
        self.async_write_ha_state()


class MyenergiHub(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, config_entry):
        super().__init__(coordinator)
        self.config_entry = config_entry
        self.coordinator = coordinator

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.coordinator.client.serial_number)},
            "name": self.coordinator.client.site_name,
            "model": "Hub",
            "manufacturer": "myenergi",
        }

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return {"integration": DOMAIN}
