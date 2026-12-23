"""Sensor platform for myenergi."""

import operator
from datetime import UTC
from datetime import datetime

import homeassistant.util.dt as dt_util
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import PERCENTAGE
from homeassistant.const import UnitOfElectricPotential
from homeassistant.const import UnitOfEnergy
from homeassistant.const import UnitOfFrequency
from homeassistant.const import UnitOfPower
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory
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
from .tariff import band_at
from .tariff import describe_schedules
from .tariff import minutes_to_text
from .tariff import price_at
from .tariff import tariff_kind

ENTITY_CATEGORY_DIAGNOSTIC = EntityCategory.DIAGNOSTIC

ICON_VOLT = "mdi:lightning-bolt"
ICON_FREQ = "mdi:sine-wave"
ICON_POWER = "mdi:flash"
ICON_HOME_BATTERY = "mdi:home-battery"
ICON_TEMP = "mdi:thermometer"


def create_meta(
    name,
    prop_name,
    device_class=None,
    unit=None,
    category=None,
    icon=None,
    state_class=None,
):
    """Create metadata for entity"""
    return {
        "name": name,
        "prop_name": prop_name,
        "device_class": device_class,
        "unit": unit,
        "category": category,
        "icon": icon,
        "state_class": state_class,
        "attrs": {},
    }


def create_power_meta(name, prop_name, category=None):
    return {
        "name": name,
        "prop_name": prop_name,
        "device_class": SensorDeviceClass.POWER,
        "unit": UnitOfPower.WATT,
        "category": category,
        "icon": "mdi:flash",
        "state_class": SensorStateClass.MEASUREMENT,
        "attrs": {},
    }


def create_energy_meta(name, prop_name, category=None):
    return {
        "name": name,
        "prop_name": prop_name,
        "device_class": SensorDeviceClass.ENERGY,
        "unit": UnitOfEnergy.KILO_WATT_HOUR,
        "category": category,
        "icon": None,
        "state_class": SensorStateClass.TOTAL_INCREASING,
        "attrs": {},
    }


# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_devices):
    """Setup sensor platform."""
    coordinator = entry.runtime_data
    sensors = []
    # Don't cause a refresh when fetching sensors
    all_devices = await coordinator.client.get_devices("all", False)
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_meta(
                "Hub firmware",
                "firmware_version",
                category=ENTITY_CATEGORY_DIAGNOSTIC,
                icon="mdi:numeric",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_meta(
                "Hub serial number",
                "serial_number",
                category=ENTITY_CATEGORY_DIAGNOSTIC,
                icon="mdi:numeric",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_power_meta(
                "Power grid",
                "power_grid",
                ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_power_meta(
                "Power export",
                "power_export",
                ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_power_meta(
                "Power import",
                "power_import",
                ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_meta(
                "Voltage grid",
                "voltage_grid",
                SensorDeviceClass.VOLTAGE,
                UnitOfElectricPotential.VOLT,
                ENTITY_CATEGORY_DIAGNOSTIC,
                ICON_VOLT,
                SensorStateClass.MEASUREMENT,
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_meta(
                "Frequency grid",
                "frequency_grid",
                None,
                UnitOfFrequency.HERTZ,
                ENTITY_CATEGORY_DIAGNOSTIC,
                ICON_FREQ,
                SensorStateClass.MEASUREMENT,
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_energy_meta(
                "Grid import today",
                "energy_imported",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_energy_meta(
                "Grid export today",
                "energy_exported",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_energy_meta(
                "Green Energy today",
                "energy_green",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_energy_meta(
                "Generated today",
                "energy_generated",
            ),
        )
    )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_power_meta(
                "Power generation",
                "power_generation",
                ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )
    )
    totals = coordinator.client.get_power_totals()
    if totals.get(CT_LOAD, None) is not None:
        sensors.append(
            MyenergiHubSensor(
                coordinator,
                entry,
                create_power_meta(
                    "Power charging",
                    "power_charging",
                    ENTITY_CATEGORY_DIAGNOSTIC,
                ),
            )
        )
    if totals.get(CT_BATTERY, None) is not None:
        sensors.append(
            MyenergiHubSensor(
                coordinator,
                entry,
                create_power_meta(
                    "Power battery",
                    "power_battery",
                    ENTITY_CATEGORY_DIAGNOSTIC,
                ),
            )
        )
    sensors.append(
        MyenergiHubSensor(
            coordinator,
            entry,
            create_power_meta(
                "Home consumption",
                "consumption_home",
                ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )
    )
    for device in all_devices:
        # Sensors available in all devices

        sensors.append(
            MyenergiDeviceDataTimestampSensor(
                coordinator,
                device,
                entry,
            )
        )
        sensors.append(
            MyenergiSensor(
                coordinator,
                device,
                entry,
                create_meta(
                    "Firmware",
                    "firmware_version",
                    category=ENTITY_CATEGORY_DIAGNOSTIC,
                    icon="mdi:numeric",
                ),
            )
        )
        sensors.append(
            MyenergiSensor(
                coordinator,
                device,
                entry,
                create_meta(
                    "Serial number",
                    "serial_number",
                    category=ENTITY_CATEGORY_DIAGNOSTIC,
                    icon="mdi:numeric",
                ),
            )
        )
        sensors.append(
            MyenergiSensor(
                coordinator,
                device,
                entry,
                create_power_meta(
                    f"{device.ct1.name} CT1",
                    "ct1.power",
                    ENTITY_CATEGORY_DIAGNOSTIC,
                ),
            )
        )
        sensors.append(
            MyenergiSensor(
                coordinator,
                device,
                entry,
                create_power_meta(
                    f"{device.ct2.name} CT2",
                    "ct2.power",
                    ENTITY_CATEGORY_DIAGNOSTIC,
                ),
            )
        )
        for key in device.ct_keys:
            if device.kind == HARVI:
                sensors.append(
                    MyenergiCTPowerSensor(coordinator, device, entry, key, None)
                )
            else:
                sensors.append(
                    MyenergiCTPowerSensor(
                        coordinator, device, entry, key, ENTITY_CATEGORY_DIAGNOSTIC
                    )
                )

        # Sensors common to Zapi and Eddi
        if device.kind in [ZAPPI, EDDI]:
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_energy_meta(
                        "Energy used today", "energy_total", ENTITY_CATEGORY_DIAGNOSTIC
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_energy_meta(
                        "Green energy today", "energy_green", ENTITY_CATEGORY_DIAGNOSTIC
                    ),
                )
            )
            for key in device.ct_keys:
                sensors.append(MyenergiCTEnergySensor(coordinator, device, entry, key))
        # Zappi and harvi
        if device.kind in [ZAPPI, EDDI, HARVI]:
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_power_meta(
                        f"{device.ct3.name} CT3",
                        "ct3.power",
                        ENTITY_CATEGORY_DIAGNOSTIC,
                    ),
                )
            )
        # Zappi only sensors
        if device.kind == ZAPPI:
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta("Number of phases", "num_phases"),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta("Status", "status", None, None, None, "mdi:ev-station"),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta("PWM", "pwm", unit=PERCENTAGE),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_energy_meta("Charge added session", "charge_added"),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Plug status",
                        "plug_status",
                        None,
                        None,
                        None,
                        "mdi:ev-plug-type2",
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Smart boost amount",
                        "smart_boost_amount",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        "mdi:rocket-launch",
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Boost amount",
                        "boost_amount",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        "mdi:rocket-launch",
                    ),
                )
            )

            if device.ct4.name != "None":
                sensors.append(
                    MyenergiSensor(
                        coordinator,
                        device,
                        entry,
                        create_power_meta(
                            f"{device.ct4.name} CT4",
                            "ct4.power",
                            ENTITY_CATEGORY_DIAGNOSTIC,
                        ),
                    )
                )
            if device.ct5.name != "None":
                sensors.append(
                    MyenergiSensor(
                        coordinator,
                        device,
                        entry,
                        create_power_meta(
                            f"{device.ct5.name} CT5",
                            "ct5.power",
                            ENTITY_CATEGORY_DIAGNOSTIC,
                        ),
                    )
                )
            if device.ct6.name != "None":
                sensors.append(
                    MyenergiSensor(
                        coordinator,
                        device,
                        entry,
                        create_power_meta(
                            f"{device.ct6.name} CT6",
                            "ct6.power",
                            ENTITY_CATEGORY_DIAGNOSTIC,
                        ),
                    )
                )
        elif device.kind == EDDI:
            # Eddi specific sensors
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta("Status", "status", None, None, None, "mdi:shower"),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_energy_meta("Energy consumed session", "consumed_session"),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Active Heater",
                        "active_heater",
                        None,
                        None,
                        None,
                        "mdi:fraction-one-half",
                    ),
                )
            )
            if device.temp_1 != -1:
                sensors.append(
                    MyenergiSensor(
                        coordinator,
                        device,
                        entry,
                        create_meta(
                            f"Temp {device.temp_name_1}",
                            "temp_1",
                            SensorDeviceClass.TEMPERATURE,
                            UnitOfTemperature.CELSIUS,
                            ENTITY_CATEGORY_DIAGNOSTIC,
                            ICON_TEMP,
                            SensorStateClass.MEASUREMENT,
                        ),
                    )
                )
            if device.temp_2 != -1:
                sensors.append(
                    MyenergiSensor(
                        coordinator,
                        device,
                        entry,
                        create_meta(
                            f"Temp {device.temp_name_2}",
                            "temp_2",
                            SensorDeviceClass.TEMPERATURE,
                            UnitOfTemperature.CELSIUS,
                            ENTITY_CATEGORY_DIAGNOSTIC,
                            ICON_TEMP,
                            SensorStateClass.MEASUREMENT,
                        ),
                    )
                )
        elif device.kind == LIBBI:
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "SoC",
                        "state_of_charge",
                        SensorDeviceClass.BATTERY,
                        PERCENTAGE,
                        None,
                        None,
                        SensorStateClass.MEASUREMENT,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Voltage",
                        "supply_voltage",
                        SensorDeviceClass.VOLTAGE,
                        UnitOfElectricPotential.VOLT,
                        ENTITY_CATEGORY_DIAGNOSTIC,
                        ICON_VOLT,
                        SensorStateClass.MEASUREMENT,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Frequency",
                        "supply_frequency",
                        None,
                        UnitOfFrequency.HERTZ,
                        ENTITY_CATEGORY_DIAGNOSTIC,
                        ICON_FREQ,
                        SensorStateClass.MEASUREMENT,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Inverter size",
                        "inverter_size",
                        None,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        ENTITY_CATEGORY_DIAGNOSTIC,
                        ICON_POWER,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Battery size",
                        "battery_size",
                        None,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        ENTITY_CATEGORY_DIAGNOSTIC,
                        ICON_POWER,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Status",
                        "status",
                        None,
                        None,
                        None,
                        ICON_HOME_BATTERY,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Grid import today",
                        "grid_import",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        SensorStateClass.TOTAL_INCREASING,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Grid export today",
                        "grid_export",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        SensorStateClass.TOTAL_INCREASING,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Battery charge today",
                        "battery_charge",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        SensorStateClass.TOTAL_INCREASING,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Battery discharge today",
                        "battery_discharge",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        SensorStateClass.TOTAL_INCREASING,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Solar generation today",
                        "generated",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        SensorStateClass.TOTAL_INCREASING,
                    ),
                )
            )
            sensors.append(
                MyenergiSensor(
                    coordinator,
                    device,
                    entry,
                    create_meta(
                        "Charge target",
                        "charge_target",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        None,
                        None,
                        None,
                    ),
                )
            )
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
    """myenergi Sensor class."""

    def __init__(self, coordinator, config_entry, meta):
        super().__init__(coordinator, config_entry, meta)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-hub-{self.coordinator.client.serial_number}-{self.meta['prop_name']}"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def state(self):
        """Return the state of the sensor."""
        prop_name = self.meta["prop_name"]
        if prop_name == "power_export":
            power = self.coordinator.client.power_grid
            return abs(min(0, power))
        elif prop_name == "power_import":
            power = self.coordinator.client.power_grid
            return max(0, power)
        return operator.attrgetter(prop_name)(self.coordinator.client)

    @property
    def unit_of_measurement(self):
        return self.meta["unit"]

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return self.meta["icon"]

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return self.meta["device_class"]

    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return self.meta.get("state_class", None)


class MyenergiSensor(MyenergiEntity, SensorEntity):
    """myenergi Sensor class."""

    def __init__(self, coordinator, device, config_entry, meta):
        super().__init__(coordinator, device, config_entry, meta)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-{self.meta['prop_name']}"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def state(self):
        """Return the state of the sensor, or None (unknown) when it is missing."""
        value = operator.attrgetter(self.meta["prop_name"])(self.device)
        # The cloud sends -1 when no boost amount is set.
        if (
            self.meta["prop_name"] in ("smart_boost_amount", "boost_amount")
            and value == -1
        ):
            return None
        return value

    @property
    def unit_of_measurement(self):
        return self.meta["unit"]

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return self.meta["icon"]

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return self.meta["device_class"]

    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return self.meta.get("state_class", None)


class MyenergiDeviceDataTimestampSensor(MyenergiEntity, SensorEntity):
    """When the myenergi cloud last got a status from the device.

    The cloud keeps sending the last status when a device stops reporting, so
    this timestamp stops moving. Users can alert on that (#805).
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator, device, config_entry):
        super().__init__(
            coordinator,
            device,
            config_entry,
            create_meta(
                "Last update",
                "device_data_timestamp",
                category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        )

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-{self.meta['prop_name']}"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def native_value(self):
        """Return the device date (dat) and time (tim), which are in UTC."""
        try:
            return datetime.strptime(
                f"{self.device.date} {self.device.time}", "%d-%m-%Y %H:%M:%S"
            ).replace(tzinfo=UTC)
        except ValueError:
            return None


class MyenergiCTEnergySensor(MyenergiEntity, SensorEntity):
    """myenergi CT Energy sensor class"""

    def __init__(self, coordinator, device, config_entry, key):
        meta = {
            "name": f"{key.replace('_', ' ')} today",
            "prop_name": key,
            "device_class": SensorDeviceClass.ENERGY,
            "unit": UnitOfEnergy.KILO_WATT_HOUR,
            "category": ENTITY_CATEGORY_DIAGNOSTIC,
            "state_class": SensorStateClass.TOTAL_INCREASING,
            "icon": None,
            "attrs": {},
        }
        self.key = key
        super().__init__(coordinator, device, config_entry, meta)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-{self.meta['prop_name']}"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def state(self):
        """Return the state of the sensor."""
        value = self.device.history_data.get(self.key, None)
        if value is None:
            return None
        return value

    @property
    def unit_of_measurement(self):
        return self.meta["unit"]

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return self.meta["icon"]

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return self.meta["device_class"]

    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return self.meta.get("state_class", None)


class MyenergiCTPowerSensor(MyenergiEntity, SensorEntity):
    """myenergi CT power sensor class"""

    def __init__(self, coordinator, device, config_entry, key, category):
        meta = {
            "name": f"power {key.replace('_', ' ')}",
            "prop_name": f"power-{key}",
            "device_class": SensorDeviceClass.POWER,
            "state_class": SensorStateClass.MEASUREMENT,
            "category": category,
            "unit": UnitOfPower.WATT,
            "icon": None,
            "attrs": {},
        }
        self.key = key
        super().__init__(coordinator, device, config_entry, meta)

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity."""
        return f"{self.config_entry.entry_id}-{self.device.serial_number}-{self.meta['prop_name']}"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self.meta["name"]

    @property
    def state(self):
        """Return the state of the sensor."""
        return self.device.ct_groups.get(self.key, None)

    @property
    def unit_of_measurement(self):
        return self.meta["unit"]

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return self.meta["icon"]

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return self.meta["device_class"]

    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return self.meta.get("state_class", None)
