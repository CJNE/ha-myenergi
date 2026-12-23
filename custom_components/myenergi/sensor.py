"""Sensor platform for myenergi."""

import operator
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import Any

import homeassistant.util.dt as dt_util
from homeassistant.components.sensor import RestoreSensor
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import PERCENTAGE
from homeassistant.const import EntityCategory
from homeassistant.const import UnitOfElectricPotential
from homeassistant.const import UnitOfEnergy
from homeassistant.const import UnitOfFrequency
from homeassistant.const import UnitOfPower
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pymyenergi import CT_BATTERY
from pymyenergi import CT_LOAD
from pymyenergi import EDDI
from pymyenergi import HARVI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI

from .const import CONF_PRICE_UNIT
from .const import DOMAIN
from .const import PRICE_UNIT_MAIN
from .entity import MyenergiEntity
from .entity import MyenergiHub
from .entity import clear_last_error_signal
from .tariff import band_at
from .tariff import describe_schedules
from .tariff import minutes_to_text
from .tariff import price_at
from .tariff import tariff_kind

# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0

# State of the "Last error" sensor when there is nothing to show
NO_ERROR = "No error"


@dataclass(frozen=True, kw_only=True)
class MyenergiSensorDescription(SensorEntityDescription):
    """Describe a sensor of a device, or of the hub.

    The functions get the pymyenergi device, or the client for hub sensors.
    """

    # Reads the value; by default the attribute named like the key
    value_fn: Callable[[Any], Any] | None = None
    # Whether to create the sensor at all
    exists_fn: Callable[[Any], bool] = lambda _: True
    # For names that include a clamp or probe name from the device
    name_fn: Callable[[Any], str] | None = None


def _power(key: str, name: str | None = None, **kwargs) -> MyenergiSensorDescription:
    """A power sensor in watt."""
    return MyenergiSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        **{"icon": "mdi:flash", **kwargs},
    )


def _energy(key: str, name: str, **kwargs) -> MyenergiSensorDescription:
    """An energy counter in kWh."""
    return MyenergiSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        **kwargs,
    )


def _clamp(number: int, **kwargs) -> MyenergiSensorDescription:
    """The power of one clamp, named after what the clamp measures."""
    return _power(
        f"ct{number}.power",
        name_fn=lambda device: f"{getattr(device, f'ct{number}').name} CT{number}",
        entity_category=EntityCategory.DIAGNOSTIC,
        **kwargs,
    )


def _optional_clamp(number: int) -> MyenergiSensorDescription:
    """A clamp that only gets a sensor when it is set up."""
    return _clamp(
        number,
        exists_fn=lambda device: getattr(device, f"ct{number}").name != "None",
    )


def _temperature(number: int) -> MyenergiSensorDescription:
    """An Eddi temperature probe; the cloud sends -1 when there is none."""
    return MyenergiSensorDescription(
        key=f"temp_{number}",
        name_fn=lambda device: f"Temp {getattr(device, f'temp_name_{number}')}",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=0,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:thermometer",
        exists_fn=lambda device: getattr(device, f"temp_{number}") != -1,
    )


def _boost_amount(key: str, name: str) -> MyenergiSensorDescription:
    """A boost amount; the cloud sends -1 when none is set."""

    def value(device):
        amount = getattr(device, key)
        return None if amount == -1 else amount

    return MyenergiSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:rocket-launch",
        value_fn=value,
    )


def _ct_group_power(
    key: str, category: EntityCategory | None
) -> MyenergiSensorDescription:
    """The total power of all clamps of one type."""
    return _power(
        f"power-{key}",
        f"power {key.replace('_', ' ')}",
        icon=None,
        entity_category=category,
        value_fn=lambda device: device.ct_groups.get(key),
    )


def _ct_group_energy(key: str) -> MyenergiSensorDescription:
    """Today's energy of all clamps of one type."""
    return _energy(
        key,
        f"{key.replace('_', ' ')} today",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda device: device.history_data.get(key),
    )


def _timestamp(device) -> datetime | None:
    """Return the device date (dat) and time (tim), which are in UTC."""
    try:
        return datetime.strptime(
            f"{device.date} {device.time}", "%d-%m-%Y %H:%M:%S"
        ).replace(tzinfo=UTC)
    except ValueError:
        return None


def _grid_power(key: str, name: str, value_fn=None, exists_fn=lambda _: True):
    """A power sensor of the hub."""
    return _power(
        key,
        name,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=value_fn,
        exists_fn=exists_fn,
    )


HUB_SENSORS = (
    MyenergiSensorDescription(
        key="firmware_version",
        name="Hub firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:numeric",
    ),
    MyenergiSensorDescription(
        key="serial_number",
        name="Hub serial number",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:numeric",
    ),
    _grid_power("power_grid", "Power grid"),
    _grid_power(
        "power_export",
        "Power export",
        value_fn=lambda client: abs(min(0, client.power_grid)),
    ),
    _grid_power(
        "power_import",
        "Power import",
        value_fn=lambda client: max(0, client.power_grid),
    ),
    MyenergiSensorDescription(
        key="voltage_grid",
        name="Voltage grid",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:lightning-bolt",
    ),
    MyenergiSensorDescription(
        key="frequency_grid",
        name="Frequency grid",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sine-wave",
    ),
    _energy("energy_imported", "Grid import today"),
    _energy("energy_exported", "Grid export today"),
    _energy("energy_green", "Green Energy today"),
    _energy("energy_generated", "Generated today"),
    _grid_power("power_generation", "Power generation"),
    _grid_power(
        "power_charging",
        "Power charging",
        exists_fn=lambda client: client.get_power_totals().get(CT_LOAD) is not None,
    ),
    _grid_power(
        "power_battery",
        "Power battery",
        exists_fn=lambda client: client.get_power_totals().get(CT_BATTERY) is not None,
    ),
    _grid_power("consumption_home", "Home consumption"),
)

# Every device
COMMON_SENSORS = (
    MyenergiSensorDescription(
        key="device_data_timestamp",
        name="Last update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_timestamp,
    ),
    MyenergiSensorDescription(
        key="firmware_version",
        name="Firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:numeric",
    ),
    MyenergiSensorDescription(
        key="serial_number",
        name="Serial number",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:numeric",
    ),
    _clamp(1),
    _clamp(2),
)


def _detailed_status(zappi) -> str | None:
    """Return the app's status text, or the raw `zsh` when it has no text."""
    status = zappi.app_status
    if status is None and zappi.zsh is not None:
        return f"Unknown: {zappi.zsh}"
    return status


ZAPPI_EDDI_SENSORS = (
    _energy(
        "energy_total", "Energy used today", entity_category=EntityCategory.DIAGNOSTIC
    ),
    _energy(
        "energy_green", "Green energy today", entity_category=EntityCategory.DIAGNOSTIC
    ),
)

ZAPPI_SENSORS = (
    MyenergiSensorDescription(key="num_phases", name="Number of phases"),
    MyenergiSensorDescription(key="status", name="Status", icon="mdi:ev-station"),
    MyenergiSensorDescription(
        key="app_status",
        name="Detailed status",
        icon="mdi:ev-station",
        value_fn=_detailed_status,
    ),
    MyenergiSensorDescription(
        key="active_boost",
        name="Active boost",
        icon="mdi:rocket-launch",
        device_class=SensorDeviceClass.ENUM,
        options=["None", "Manual", "Smart", "Timer"],
    ),
    MyenergiSensorDescription(
        key="pwm", name="PWM", native_unit_of_measurement=PERCENTAGE
    ),
    _energy("charge_added", "Charge added session"),
    MyenergiSensorDescription(
        key="plug_status", name="Plug status", icon="mdi:ev-plug-type2"
    ),
    _boost_amount("smart_boost_amount", "Smart boost amount"),
    _boost_amount("boost_amount", "Boost amount"),
    _optional_clamp(4),
    _optional_clamp(5),
    _optional_clamp(6),
)

EDDI_SENSORS = (
    MyenergiSensorDescription(key="status", name="Status", icon="mdi:shower"),
    _energy("consumed_session", "Energy consumed session"),
    MyenergiSensorDescription(
        key="active_heater", name="Active Heater", icon="mdi:fraction-one-half"
    ),
    _temperature(1),
    _temperature(2),
)

LIBBI_SENSORS = (
    MyenergiSensorDescription(
        key="state_of_charge",
        name="SoC",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MyenergiSensorDescription(
        key="supply_voltage",
        name="Voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:lightning-bolt",
    ),
    MyenergiSensorDescription(
        key="supply_frequency",
        name="Frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sine-wave",
    ),
    MyenergiSensorDescription(
        key="inverter_size",
        name="Inverter size",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:flash",
    ),
    MyenergiSensorDescription(
        key="battery_size",
        name="Battery size",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:flash",
    ),
    MyenergiSensorDescription(key="status", name="Status", icon="mdi:home-battery"),
    _energy("grid_import", "Grid import today"),
    _energy("grid_export", "Grid export today"),
    _energy("battery_charge", "Battery charge today"),
    _energy("battery_discharge", "Battery discharge today"),
    _energy("generated", "Solar generation today"),
    # A setting, not a measurement or a counter: no state class
    MyenergiSensorDescription(
        key="charge_target",
        name="Charge target",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
)


def _device_sensors(device) -> list[MyenergiSensorDescription]:
    """Return the sensors of one device."""
    # Harvi clamp totals are its main readings, so they are not diagnostic
    category = None if device.kind == HARVI else EntityCategory.DIAGNOSTIC
    descriptions = [
        *COMMON_SENSORS,
        *(_ct_group_power(key, category) for key in device.ct_keys),
    ]
    if device.kind in (ZAPPI, EDDI):
        descriptions += ZAPPI_EDDI_SENSORS
        descriptions += [_ct_group_energy(key) for key in device.ct_keys]
    if device.kind in (ZAPPI, EDDI, HARVI):
        descriptions.append(_clamp(3))
    if device.kind == ZAPPI:
        descriptions += ZAPPI_SENSORS
    elif device.kind == EDDI:
        descriptions += EDDI_SENSORS
    elif device.kind == LIBBI:
        descriptions += LIBBI_SENSORS
    return [
        description for description in descriptions if description.exists_fn(device)
    ]


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup sensor platform."""
    coordinator = entry.runtime_data
    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    sensors = [
        MyenergiHubSensor(coordinator, entry, description)
        for description in HUB_SENSORS
        if description.exists_fn(coordinator.client)
    ]
    sensors += [
        MyenergiSensor(coordinator, device, entry, description)
        for device in all_devices
        for description in _device_sensors(device)
    ]
    sensors += [
        ZappiLastErrorSensor(coordinator, device, entry)
        for device in all_devices
        if device.kind == ZAPPI
    ]
    # Account tariff sensors, present only when the app login is configured.
    tariff_coordinator = getattr(coordinator, "tariff", None)
    if tariff_coordinator is not None:
        site_name = coordinator.client.site_name
        hub_serial = coordinator.client.serial_number
        sensors.append(
            EnergySupplierSensor(tariff_coordinator, entry, hub_serial, site_name)
        )
        sensors.append(
            EnergyTariffSensor(tariff_coordinator, entry, hub_serial, site_name)
        )
        sensors.append(
            ImportPriceSensor(tariff_coordinator, entry, hub_serial, site_name)
        )

    async_add_devices(sensors)


class MyenergiTariffSensor(CoordinatorEntity, SensorEntity):
    """Base class for sensors fed by the account tariff coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, config_entry, hub_serial, site_name):
        super().__init__(coordinator)
        self.config_entry = config_entry
        self._hub_serial = hub_serial
        self._site_name = site_name

    @property
    def device_info(self):
        """Group these under the existing hub device."""
        return {
            "identifiers": {(DOMAIN, self._hub_serial)},
            "name": self._site_name,
            "model": "Hub",
            "manufacturer": "myenergi",
        }

    @property
    def available(self):
        return self.coordinator.last_update_success and bool(self.coordinator.data)

    @property
    def _provider(self):
        return (self.coordinator.data or {}).get("provider") or {}

    @property
    def _schedules(self):
        return (self.coordinator.data or {}).get("schedules") or []

    @property
    def extra_state_attributes(self):
        return {"integration": DOMAIN}


class EnergySupplierSensor(MyenergiTariffSensor):
    """The electricity supplier set on the myenergi account."""

    _attr_translation_key = "energy_supplier"
    _attr_icon = "mdi:transmission-tower"

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self._hub_serial}-energy_supplier"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self._provider.get("energyProvider")


class EnergyTariffSensor(MyenergiTariffSensor):
    """The tariff set on the myenergi account, with its price schedule."""

    _attr_translation_key = "energy_tariff"
    _attr_icon = "mdi:cash-clock"

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self._hub_serial}-energy_tariff"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self._provider.get("tariffName")

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        provider = self._provider
        schedules = self._schedules
        return {
            "integration": DOMAIN,
            "tariff_type": tariff_kind(provider) if provider else None,
            "is_economy": provider.get("isEconomy"),
            "is_flexible": provider.get("isFlexible"),
            "country": provider.get("country"),
            "schedule_count": len(schedules),
            "schedules": describe_schedules(schedules),
        }


class ImportPriceSensor(MyenergiTariffSensor):
    """The import price in effect now.

    Read from the saved price schedule, or from myenergi's half-hour prices when
    there is none (a dynamic tariff). Neither carries a timezone, so both are
    read as local wall-clock time for the location.
    """

    _attr_translation_key = "import_price"
    _attr_icon = "mdi:cash"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def _in_main_unit(self) -> bool:
        return self.config_entry.options.get(CONF_PRICE_UNIT) == PRICE_UNIT_MAIN

    @property
    def native_unit_of_measurement(self):
        """Pence or cents per kWh, or the currency itself.

        The tariff is taken to be in the currency set in Home Assistant.
        """
        currency = self.hass.config.currency
        if self._in_main_unit:
            return f"{currency}/kWh"
        return "p/kWh" if currency == "GBP" else "ct/kWh"

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self._hub_serial}-import_price"

    def _current_band(self):
        now = dt_util.now()
        if self._schedules:
            return band_at(self._schedules, now)
        current = price_at((self.coordinator.data or {}).get("prices") or [], now)
        if current is None:
            return None
        start, price = current
        minute = start.hour * 60 + start.minute
        return {"fromMinutes": minute, "toMinutes": minute + 30, "price": price}

    @property
    def native_value(self):
        """Return the state of the sensor."""
        band = self._current_band()
        if band is None:
            return None
        price = band.get("price")
        if price is not None and self._in_main_unit:
            return price / 100
        return price

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        band = self._current_band()
        provider = self._provider
        return {
            "integration": DOMAIN,
            "band_start": minutes_to_text(band["fromMinutes"]) if band else None,
            "band_end": minutes_to_text(band["toMinutes"]) if band else None,
            "tariff_type": tariff_kind(provider) if provider else None,
            "schedules": describe_schedules(self._schedules),
        }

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
        # No price for this half hour and no schedule: ask again now, for
        # example after midnight when tomorrow's prices were not out yet
        if not self._schedules and self._current_band() is None:
            self.hass.async_create_task(self.coordinator.async_request_refresh())


class MyenergiHubSensor(MyenergiHub, SensorEntity):
    """A sensor of the hub: a total for the whole site."""

    entity_description: MyenergiSensorDescription

    def __init__(
        self, coordinator, config_entry, description: MyenergiSensorDescription
    ):
        super().__init__(coordinator, config_entry)
        self.entity_description = description
        self._attr_unique_id = f"{config_entry.entry_id}-hub-{coordinator.client.serial_number}-{description.key}"

    @property
    def native_value(self):
        """Return the value of the sensor."""
        value_fn = self.entity_description.value_fn or operator.attrgetter(
            self.entity_description.key
        )
        return value_fn(self.coordinator.client)


class MyenergiSensor(MyenergiEntity, SensorEntity):
    """A sensor of one device."""

    entity_description: MyenergiSensorDescription

    def __init__(
        self,
        coordinator,
        device,
        config_entry,
        description: MyenergiSensorDescription,
    ):
        super().__init__(coordinator, device, config_entry)
        self.entity_description = description
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-{description.key}"
        )
        if description.name_fn:
            self._attr_name = description.name_fn(device)

    @property
    def native_value(self):
        """Return the value of the sensor, or None (unknown) when it is missing."""
        value_fn = self.entity_description.value_fn or operator.attrgetter(
            self.entity_description.key
        )
        return value_fn(self.device)


class ZappiLastErrorSensor(MyenergiEntity, RestoreSensor):
    """The last fault of a Zappi, kept until the user clears it."""

    _attr_name = "Last error"
    _attr_icon = "mdi:alert-circle-outline"
    _attr_native_value = NO_ERROR
    # When the last error appeared, and the fault of the previous poll
    _error_time: datetime | None = None
    _active_fault: str | None = None

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            {"attrs": {}, "category": EntityCategory.DIAGNOSTIC},
        )
        self._attr_unique_id = (
            f"{config_entry.entry_id}-{device.serial_number}-last_error"
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last error, and listen to the clear button."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) and last.native_value:
            self._attr_native_value = last.native_value
            self._active_fault = last.native_value
            if (state := await self.async_get_last_state()) and (
                time := state.attributes.get("time")
            ):
                self._error_time = dt_util.parse_datetime(time)
        self._keep_current_fault()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                clear_last_error_signal(self.config_entry, self.device),
                self._clear,
            )
        )

    def _keep_current_fault(self) -> None:
        """Remember the fault the Zappi reports now, if any."""
        fault = self.device.fault
        if fault and fault != self._active_fault:
            self._attr_native_value = fault
            self._error_time = dt_util.utcnow()
        self._active_fault = fault

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Add when the last error appeared."""
        attrs = super().extra_state_attributes
        if self._error_time:
            attrs["time"] = self._error_time
        return attrs

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle a new poll."""
        self._keep_current_fault()
        super()._handle_coordinator_update()

    @callback
    def _clear(self) -> None:
        """Forget the last error; a fault that is still there returns next poll."""
        self._attr_native_value = NO_ERROR
        self._error_time = None
        self._active_fault = None
        self.async_write_ha_state()
