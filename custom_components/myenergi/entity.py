"""MyenergiEntity class"""

import datetime
import logging
from collections.abc import Awaitable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pymyenergi.eddi import BOOST_TARGETS
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import UnsupportedCommand

from .const import DOMAIN
from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .coordinator import MyenergiTariffDataUpdateCoordinator

_LOGGER: logging.Logger = logging.getLogger(__package__)


def clear_last_error_signal(config_entry, device) -> str:
    """Return the signal the "Clear last error" button sends to the sensor."""
    return f"{DOMAIN}_clear_last_error_{config_entry.entry_id}_{device.serial_number}"


def cannot_run(key: str, **placeholders: str) -> ServiceValidationError:
    """Return the error for an action that cannot work as asked."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def last_seen(device) -> datetime.datetime | None:
    """Return when the device last reported: its date (dat) and time (tim), in UTC."""
    try:
        return datetime.datetime.strptime(
            f"{device.date} {device.time}", "%d-%m-%Y %H:%M:%S"
        ).replace(tzinfo=datetime.UTC)
    except ValueError:
        return None


def hub_device_info(client) -> dict[str, Any]:
    """Describe the hub in the device registry, as arguments for DeviceInfo."""
    return {
        "identifiers": {(DOMAIN, client.serial_number)},
        "name": client.site_name,
        "model": "Hub",
        "manufacturer": "myenergi",
    }


def connected_via(
    hass: HomeAssistant, entry_id: str, identifier: tuple[str, Any]
) -> dict[str, Any]:
    """Link a device to the registered device it is connected through.

    Returns arguments for DeviceInfo.
    """
    # Home Assistant before 2026.8 only knows "via_device"; 2027.8 removes it
    if not hasattr(dr, "async_get_device_id_by_identifier"):
        return {"via_device": identifier}
    return {
        "via_device_id": dr.async_get_device_id_by_identifier(
            hass, identifier, config_entry_id=entry_id
        )
    }


class MyenergiEntity(CoordinatorEntity[MyenergiDataUpdateCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        # Any: the platforms use what only their kind of device has
        device: Any,
        config_entry: MyenergiConfigEntry,
        meta: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.device = device
        self.coordinator = coordinator
        self.config_entry = config_entry
        self.meta: dict[str, Any]
        if meta is None:
            self.meta = {"attrs": {}}
        else:
            self.meta = meta
            if self.meta.get("category", None) is not None:
                self.meta["category"] = EntityCategory(self.meta["category"])

    @property
    def device_info(self):
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.serial_number)},
            name=self.device.name,
            model=self.device.kind.capitalize(),
            manufacturer="myenergi",
            sw_version=self.device.firmware_version,
            **connected_via(
                self.hass,
                self.config_entry.entry_id,
                (DOMAIN, self.coordinator.client.serial_number),
            ),
        )

    @property
    def available(self) -> bool:
        """Unavailable once the hub's replies have left the device out too long."""
        return super().available and not self.device.is_gone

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
        self, command: Awaitable[Any], ignored: str | None = None
    ) -> None:
        """Send a command to the myenergi cloud, then poll to show the result.

        A failed command raises a readable error.

        pymyenergi returns False when it did not send a command; `ignored` is the
        error to show then.
        """
        try:
            result = await command
        except TimeoutException as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_timeout"
            ) from err
        except UnsupportedCommand as err:
            raise cannot_run("not_supported") from err
        except MyenergiException as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"reason": err.message or type(err).__name__},
            ) from err
        if result is False and ignored:
            raise cannot_run(ignored)
        self.coordinator.async_refresh_after_command()
        self.async_write_ha_state()

    def _device_command(self, name: str):
        """Return the device's command; the action may target another kind of device."""
        command = getattr(self.device, name, None)
        if command is None:
            raise cannot_run("not_supported")
        return command

    async def start_boost(self, amount: int) -> None:
        """Start boost."""
        _LOGGER.debug("Start boost called, amount %s", amount)
        start = self._device_command("start_boost")
        await self.send_command(start(amount), ignored="boost_needs_eco")

    async def start_eddi_boost(self, target: str, time: int) -> None:
        """Start eddi boost."""
        _LOGGER.debug("Start eddi boost called, time %s target %s", time, target)
        boost = self._device_command("manual_boost")
        if target.lower().replace(" ", "") not in BOOST_TARGETS:
            raise cannot_run("unknown_boost_target", target=target)
        await self.send_command(boost(target, time))

    async def start_smart_boost(self, amount: int, when: datetime.time) -> None:
        """Start smart boost."""
        _LOGGER.debug("Start smart boost called, amount %s when %s", amount, when)
        start = self._device_command("start_smart_boost")
        await self.send_command(start(amount, f"{when:%H%M}"))

    async def stop_boost(self) -> None:
        """Stop boost."""
        _LOGGER.debug("Stop boost called")
        await self.send_command(self._device_command("stop_boost")())

    async def unlock(self) -> None:
        """Unlock."""
        _LOGGER.debug("unlock called")
        await self.send_command(self._device_command("unlock")())

    async def libbi_set_charge_target(self, chargetarget: int) -> None:
        """Set libbi charge target."""
        _LOGGER.debug("Setting libbi charge target to %s Wh", chargetarget)
        set_target = self._device_command("set_charge_target")
        await self.send_command(set_target(chargetarget), ignored="needs_app_login")


class MyenergiHub(CoordinatorEntity[MyenergiDataUpdateCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator, config_entry):
        super().__init__(coordinator)
        self.config_entry = config_entry
        self.coordinator = coordinator

    @property
    def device_info(self):
        return DeviceInfo(**hub_device_info(self.coordinator.client))

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return {"integration": DOMAIN}


class MyenergiTariffEntity(CoordinatorEntity[MyenergiTariffDataUpdateCoordinator]):
    """An entity of the electricity tariff, fed by the tariff coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, config_entry, hub_serial, site_name, key: str):
        super().__init__(coordinator)
        self.config_entry = config_entry
        self._hub_serial = hub_serial
        self._site_name = site_name
        self._attr_translation_key = key
        self._attr_unique_id = f"{config_entry.entry_id}-{hub_serial}-{key}"

    @property
    def device_info(self):
        """The electricity tariff of the hub's site, a service of its own.

        It needs the app login. The identifier keeps its old "account" ending, so
        that the device of earlier versions stays the same device.
        """
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.config_entry.entry_id}-account")},
            translation_key="tariff",
            translation_placeholders={"site": self._site_name},
            model="Electricity tariff",
            manufacturer="myenergi",
            entry_type=DeviceEntryType.SERVICE,
            **connected_via(
                self.hass, self.config_entry.entry_id, (DOMAIN, self._hub_serial)
            ),
        )

    @property
    def available(self):
        return self.coordinator.last_update_success and bool(self.coordinator.data)

    @property
    def extra_state_attributes(self):
        return {"integration": DOMAIN}

    async def async_added_to_hass(self):
        """Recompute on each half hour, not only when the coordinator refreshes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._handle_slot_boundary, minute=[0, 30], second=5
            )
        )

    @callback
    def _handle_slot_boundary(self, _now):
        self.async_write_ha_state()
