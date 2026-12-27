"""MyenergiEntity class"""

import datetime
from collections.abc import Awaitable
from typing import Any
from typing import override

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pymyenergi.base_device import BaseDevice
from pymyenergi.client import MyenergiClient
from pymyenergi.exceptions import MyenergiException
from pymyenergi.exceptions import TimeoutException
from pymyenergi.exceptions import UnsupportedCommand
from pymyenergi.zappi import Zappi

from .const import DOMAIN
from .coordinator import MyenergiConfigEntry
from .coordinator import MyenergiDataUpdateCoordinator
from .coordinator import MyenergiTariffDataUpdateCoordinator


def clear_last_error_signal(config_entry: MyenergiConfigEntry, device: Zappi) -> str:
    """Return the signal the "Clear last error" button sends to the sensor."""
    return f"{DOMAIN}_clear_last_error_{config_entry.entry_id}_{device.serial_number}"


def cannot_run(key: str, **placeholders: str) -> ServiceValidationError:
    """Return the error for an action that cannot work as asked."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def last_seen(device: BaseDevice) -> datetime.datetime | None:
    """Return when the device last reported: its date (dat) and time (tim), in UTC."""
    try:
        return datetime.datetime.strptime(
            f"{device.date} {device.time}", "%d-%m-%Y %H:%M:%S"
        ).replace(tzinfo=datetime.UTC)
    except ValueError:
        return None


def hub_device_info(client: MyenergiClient) -> dict[str, Any]:
    """Describe the hub in the device registry, as arguments for DeviceInfo."""
    return {
        "identifiers": {(DOMAIN, client.serial_number)},
        "name": client.site_name,
        "model": "Hub",
        "manufacturer": "myenergi",
        "serial_number": client.serial_number,
        "sw_version": client.firmware_version,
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


def wants_app_entity(
    hass: HomeAssistant,
    entry: MyenergiConfigEntry,
    platform: Platform,
    device: BaseDevice,
    key: str,
) -> bool:
    """Whether to create an entity that never gets a value without the app login.

    Older versions always created it; an existing one is kept.
    """
    if entry.runtime_data.tariff is not None:
        return True
    unique_id = f"{entry.entry_id}-{device.serial_number}-{key}"
    registry = er.async_get(hass)
    return registry.async_get_entity_id(platform, DOMAIN, unique_id) is not None


class MyenergiEntity(CoordinatorEntity[MyenergiDataUpdateCoordinator]):
    """An entity of one device. The key makes its unique ID; never change a key."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        # Any: the platforms use what only their kind of device has
        device: Any,
        config_entry: MyenergiConfigEntry,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self.device = device
        self.config_entry = config_entry
        self._attr_unique_id = f"{config_entry.entry_id}-{device.serial_number}-{key}"

    @property
    @override
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.serial_number)},
            name=self.device.name,
            model=self.device.kind.capitalize(),
            manufacturer="myenergi",
            serial_number=str(self.device.serial_number),
            sw_version=self.device.firmware_version,
            **connected_via(
                self.hass,
                self.config_entry.entry_id,
                (DOMAIN, self.coordinator.client.serial_number),
            ),
        )

    @property
    @override
    def available(self) -> bool:
        """Unavailable once the hub's replies have left the device out too long."""
        return super().available and not self.device.is_gone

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


class MyenergiHubEntity(CoordinatorEntity[MyenergiDataUpdateCoordinator]):
    """An entity of the hub, fed by the same coordinator as the devices."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: MyenergiDataUpdateCoordinator,
        config_entry: MyenergiConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self.config_entry = config_entry

    @property
    @override
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**hub_device_info(self.coordinator.client))


class MyenergiTariffEntity(CoordinatorEntity[MyenergiTariffDataUpdateCoordinator]):
    """An entity of the electricity tariff, fed by the tariff coordinator."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: MyenergiTariffDataUpdateCoordinator,
        config_entry: MyenergiConfigEntry,
        hub_serial: str | None,
        site_name: str,
        key: str,
    ) -> None:
        # The key tells the coordinator that someone shows the tariff
        super().__init__(coordinator, key)
        self.config_entry = config_entry
        self._site_name = site_name
        self._attr_translation_key = key
        self._attr_unique_id = f"{config_entry.entry_id}-{hub_serial}-{key}"

    @property
    @override
    def device_info(self) -> DeviceInfo:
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
        )

    @property
    @override
    def available(self) -> bool:
        """Unavailable until the tariff has been read, and after a failed read."""
        return self.coordinator.last_update_success and bool(self.coordinator.data)
