"""Sensor platform for myenergi."""

import operator
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

import homeassistant.util.dt as dt_util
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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.restore_state import RestoredExtraData
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from pymyenergi import CT_BATTERY
from pymyenergi import CT_LOAD
from pymyenergi import EDDI
from pymyenergi import HARVI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.eddi import STATES as EDDI_STATES
from pymyenergi.libbi import STATES as LIBBI_STATES
from pymyenergi.zappi import PLUG_STATES
from pymyenergi.zappi import STATES as ZAPPI_STATES
from pymyenergi.zappi import ZSH_STATUS

from .const import DOMAIN
from .entity import MyenergiEntity
from .entity import MyenergiHub
from .entity import clear_last_error_signal
from .entity import connected_via
from .tariff import band_at
from .tariff import describe_schedules
from .tariff import main_unit
from .tariff import minutes_to_text
from .tariff import price_at
from .tariff import tariff_kind

# The coordinator does the reading; nothing to limit.
PARALLEL_UPDATES = 0

# State of the "Last error" sensor when there is nothing to show
NO_ERROR = "No error"

# Longest time between two power readings that still counts as energy. The update
# interval can be up to 5 minutes, so one missed reading is allowed.
MAX_READING_GAP = timedelta(minutes=10)


@dataclass(frozen=True, kw_only=True)
class MyenergiSensorDescription(SensorEntityDescription):
    """Describe a sensor of a device, or of the hub.

    The functions get the pymyenergi device, or the client for hub sensors.
    """

    # Reads the value; by default the attribute named like the key
    value_fn: Callable[[Any], Any] | None = None
    # Whether to create the sensor at all
    exists_fn: Callable[[Any], bool] = lambda _: True
    # Keep a sensor an older version created, even if exists_fn now says no
    keep_existing: bool = False
    # The type of the clamp that measures this, such as "ct_grid"
    clamp_type_fn: Callable[[Any], str] | None = None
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


def _energy(
    key: str,
    name: str,
    state_class: SensorStateClass = SensorStateClass.TOTAL_INCREASING,
    **kwargs,
) -> MyenergiSensorDescription:
    """An energy counter in kWh."""
    return MyenergiSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=state_class,
        **kwargs,
    )


def _clamp_type(name: str) -> str:
    """A clamp type inside a name: "Internal Load" reads "internal load"."""
    # Abbreviations keep their capitals: AC, DC, DCPV
    return " ".join(word if word.isupper() else word.lower() for word in name.split())


def _ct_group_label(key: str) -> str:
    """The start of a clamp total's name: "ct_internal_load" is "Internal load"."""
    words = key.removeprefix("ct_").split("_")
    label = " ".join(
        word.upper() if word in ("ac", "dc", "dcpv") else word for word in words
    )
    return label[0].upper() + label[1:]


def _clamp_name(number: int, device) -> str:
    """For example "CT1 internal load power"; "CT2 power" when it is not set up."""
    name = getattr(device, f"ct{number}").name
    if name == "None":
        return f"CT{number} power"
    return f"CT{number} {_clamp_type(name)} power"


def _clamp(number: int, **kwargs) -> MyenergiSensorDescription:
    """The power of one clamp that is set up, named after what it measures."""
    return _power(
        f"ct{number}.power",
        name_fn=lambda device: _clamp_name(number, device),
        clamp_type_fn=lambda device: getattr(device, f"ct{number}").name_as_key,
        exists_fn=lambda device: getattr(device, f"ct{number}").name != "None",
        entity_category=EntityCategory.DIAGNOSTIC,
        **kwargs,
    )


def _status(
    field: str,
    names: Iterable[str],
    key: str = "status",
    name: str = "Status",
    read: Callable | None = None,
    **kwargs,
) -> MyenergiSensorDescription:
    """A sensor with a fixed list of states, read from `field`.

    `names` are pymyenergi's names for the codes. A missing value, or a code
    without a name, shows as unknown. `read` gets the text from the device;
    without it the property named `key` is read.
    """
    # "Unkn0" and "Unkn2" are pymyenergi's placeholders for codes without a name
    options = [
        text for text in dict.fromkeys(names) if text and not text.startswith("Unkn")
    ]

    def value(device):
        # pymyenergi reads a missing status as "Paused" or "On"
        if device.data.get(field) is None:
            return None
        text = read(device) if read else getattr(device, key)
        # Home Assistant raises an error for a state that is not in the list
        return text if text in options else None

    return MyenergiSensorDescription(
        key=key,
        name=name,
        device_class=SensorDeviceClass.ENUM,
        options=options,
        value_fn=value,
        **kwargs,
    )


def _zappi_status_detailed(zappi) -> str | None:
    """Return the app's name for `zsh`."""
    # For zsh 6 pymyenergi takes the text from `sta` and the lock bits
    return None if zappi.zsh == 6 else zappi.app_status


# What the car and the charger are doing together
ZAPPI_OVERALL_OPTIONS = ["Disconnected", "Paused", "Charging", "Completed", "Fault"]


def _zappi_overall_status(zappi) -> str | None:
    """Sum up the plug (`pst`), the charger (`sta`) and faults (`zsh`)."""
    plug = zappi.plug_status
    if plug == "Fault" or zappi.fault:
        return "Fault"
    if plug == "EV Disconnected":
        return "Disconnected"
    if zappi.is_charging:
        return "Charging"
    if not plug or zappi.data.get("sta") is None:
        return None
    charger = zappi.status
    if charger == "Completed":
        return "Completed"
    return "Paused" if charger in ZAPPI_STATES and "Unkn" not in charger else None


# The Libbi's `sta` names, summed up
LIBBI_OVERALL = {
    "Charging": ("Charging", "Duration Charging", "Target Charge", "Boosting"),
    "Discharging": ("Discharging", "Duration Drain"),
    "Idle": ("On", "Idle"),
    "Stopped": ("Off", "Stopped"),
    "Full": ("Battery Full", "Full"),
    "Empty": ("Battery Empty",),
    "Maintenance": (
        "BMS Calibrating",
        "SoC Recovery",
        "Calibration Charge",
        "Upgrading DSP",
        "Upgrading ARM",
        "BMS Upgrading",
    ),
}
LIBBI_OVERALL_OPTIONS = [*LIBBI_OVERALL, "Fault"]
# The `sta` codes that are faults
LIBBI_FAULTS = {58, 106, 107, *range(151, 188), *range(201, 233)}


def _libbi_overall_status(libbi) -> str | None:
    """Sum up `sta`; None when it is missing or has no name."""
    sta = libbi.data.get("sta")
    if sta is None or (name := libbi.status) is None:
        return None
    if sta in LIBBI_FAULTS:
        return "Fault"
    return next(
        (state for state, names in LIBBI_OVERALL.items() if name in names), None
    )


def _temperature(number: int) -> MyenergiSensorDescription:
    """An Eddi temperature probe; the cloud sends -1 when there is none."""
    return MyenergiSensorDescription(
        key=f"temp_{number}",
        name_fn=lambda device: f"{getattr(device, f'temp_name_{number}')} temperature",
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
        f"{_ct_group_label(key)} power",
        icon=None,
        entity_category=category,
        value_fn=lambda device: device.ct_groups.get(key),
        clamp_type_fn=lambda _: key,
    )


def _ct_group_energy(key: str) -> MyenergiSensorDescription:
    """Today's energy of all clamps of one type."""
    # Grid and battery clamps measure both ways: one direction minus the other
    is_net = "grid" in key or "battery" in key
    return _energy(
        key,
        f"{_ct_group_label(key)} {'net ' if is_net else ''}energy today",
        # A net counter can go down, so it is not "total increasing"
        state_class=(
            SensorStateClass.TOTAL if is_net else SensorStateClass.TOTAL_INCREASING
        ),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda device: device.history_data.get(key),
        clamp_type_fn=lambda _: key,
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


def _grid_export(client) -> int | None:
    """Return the power going to the grid, or None without a reading."""
    if client.power_grid is None:
        return None
    return abs(min(0, client.power_grid))


def _grid_import(client) -> int | None:
    """Return the power coming from the grid, or None without a reading."""
    if client.power_grid is None:
        return None
    return max(0, client.power_grid)


HUB_SENSORS = (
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
    _grid_power("power_grid", "Grid power"),
    _grid_power(
        "power_export",
        "Grid export power",
        value_fn=_grid_export,
    ),
    _grid_power(
        "power_import",
        "Grid import power",
        value_fn=_grid_import,
    ),
    MyenergiSensorDescription(
        key="voltage_grid",
        name="Grid voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:lightning-bolt",
    ),
    MyenergiSensorDescription(
        key="frequency_grid",
        name="Grid frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=2,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sine-wave",
    ),
    _energy("energy_imported", "Grid import energy today"),
    _energy("energy_exported", "Grid export energy today"),
    _energy("energy_green", "Green energy today"),
    _energy("energy_generated", "Solar generation energy today"),
    _grid_power("power_generation", "Solar generation power"),
    _grid_power(
        "power_charging",
        "Total charging power",
        exists_fn=lambda client: CT_LOAD in client.get_power_totals(),
    ),
    _grid_power(
        "power_battery",
        "Battery power",
        exists_fn=lambda client: CT_BATTERY in client.get_power_totals(),
    ),
    _grid_power("consumption_home", "Home power"),
)

# Like Home power, but it uses the solar sensor of the options
HOUSE_POWER = _power("house_power", "House power - corrected")

# Energy that myenergi does not count; the value is the power it is made from.
# These functions get the coordinator, which knows the solar sensor.
HOME_ENERGY = _energy(
    "energy_home",
    "Home energy today",
    # Home power can be negative for a moment, so the energy can go down
    state_class=SensorStateClass.TOTAL,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda coordinator: coordinator.client.consumption_home,
)
HOUSE_ENERGY = _energy(
    "energy_house",
    "House energy - corrected",
    state_class=SensorStateClass.TOTAL,
    value_fn=lambda coordinator: coordinator.house_power,
)


def _smart_boost_ready_by(zappi) -> str | None:
    """Return the time a smart boost must be finished, as HH:MM."""
    # The library calls these the start time; the app uses them as ready-by
    hour, minute = zappi.smart_boost_start_hour, zappi.smart_boost_start_minute
    if hour is None or minute is None or not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    return f"{hour:02d}:{minute:02d}"


# Every device
COMMON_SENSORS = (
    MyenergiSensorDescription(
        key="device_data_timestamp",
        name="Last seen",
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
    # Older versions also created sensors for unused clamps 1 to 3
    _clamp(1, keep_existing=True),
    _clamp(2, keep_existing=True),
)

ZAPPI_EDDI_SENSORS = (
    _energy(
        "energy_total",
        "Consumed energy today",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _energy(
        "energy_green", "Green energy today", entity_category=EntityCategory.DIAGNOSTIC
    ),
)

ZAPPI_SENSORS = (
    MyenergiSensorDescription(
        key="num_phases",
        name="Number of phases",
        # pymyenergi gives an empty text for a missing or unknown setting
        value_fn=lambda device: device.num_phases or None,
    ),
    MyenergiSensorDescription(
        key="overall_status",
        name="Status",
        icon="mdi:ev-station",
        device_class=SensorDeviceClass.ENUM,
        options=ZAPPI_OVERALL_OPTIONS,
        value_fn=_zappi_overall_status,
    ),
    _status(
        "sta",
        ZAPPI_STATES,
        name="Charger status",
        icon="mdi:ev-station",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _status(
        "zsh",
        ZSH_STATUS.values(),
        key="status_detailed",
        name="Status detailed",
        read=_zappi_status_detailed,
        icon="mdi:ev-station",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    MyenergiSensorDescription(
        key="pwm", name="PWM", native_unit_of_measurement=PERCENTAGE
    ),
    _energy("charge_added", "Charge added session"),
    _status(
        "pst",
        PLUG_STATES.values(),
        key="plug_status",
        name="EV status",
        icon="mdi:ev-plug-type2",
    ),
    _boost_amount("smart_boost_amount", "Smart boost amount"),
    _boost_amount("boost_amount", "Boost amount"),
    MyenergiSensorDescription(
        key="smart_boost_ready_by",
        name="Smart boost ready by",
        icon="mdi:clock-end",
        value_fn=_smart_boost_ready_by,
    ),
    _clamp(4),
    _clamp(5),
    _clamp(6),
)

EDDI_SENSORS = (
    _status("sta", EDDI_STATES, icon="mdi:shower"),
    _energy("consumed_session", "Consumed energy session"),
    MyenergiSensorDescription(
        key="active_heater", name="Active heater", icon="mdi:fraction-one-half"
    ),
    _temperature(1),
    _temperature(2),
    # Only an Eddi+ has clamps 4 to 6
    _clamp(4),
    _clamp(5),
    _clamp(6),
)

LIBBI_SENSORS = (
    MyenergiSensorDescription(
        key="state_of_charge",
        name="State of charge",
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
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=2,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sine-wave",
    ),
    MyenergiSensorDescription(
        key="inverter_size",
        name="Inverter size",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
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
    MyenergiSensorDescription(
        key="overall_status",
        name="Status",
        icon="mdi:home-battery",
        device_class=SensorDeviceClass.ENUM,
        options=LIBBI_OVERALL_OPTIONS,
        value_fn=_libbi_overall_status,
    ),
    _status(
        "sta",
        LIBBI_STATES.values(),
        name="Status detailed",
        icon="mdi:home-battery",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _energy("grid_import", "Grid import energy today"),
    _energy("grid_export", "Grid export energy today"),
    _energy("battery_charge", "Battery charge energy today"),
    _energy("battery_discharge", "Battery discharge energy today"),
    _energy("generated", "Solar generation energy today"),
    # A setting, not a measurement or a counter: no state class
    MyenergiSensorDescription(
        key="charge_target",
        name="Charge target energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
)


# Figures about the whole house, which the hub already has. Older versions also
# created them on every device; existing ones are kept.
ON_HUB_KEYS = (
    "power-ct_grid",
    "power-ct_generation",
    "power-ct_ac_battery",
    "ct_grid",
    "ct_generation",
    "grid_import",
    "grid_export",
    "generated",
)

# Clamps that measure the device itself, or nothing
OWN_CLAMP_TYPES = ("ct_internal_load", "ct_dcpv", "ct_none")


def _is_external_clamp(device, description: MyenergiSensorDescription) -> bool:
    """Whether a clamp measures a wire elsewhere in the house.

    Measuring is all a Harvi does, so its clamps are its own.
    """
    if description.clamp_type_fn is None or device.kind == HARVI:
        return False
    return description.clamp_type_fn(device) not in OWN_CLAMP_TYPES


def _has_sensor(
    device, description: MyenergiSensorDescription, existing_keys: set[str]
) -> bool:
    """Whether the device gets this sensor."""
    is_existing = description.key in existing_keys
    # Measuring is all a Harvi does, so it keeps its totals
    if description.key in ON_HUB_KEYS and device.kind != HARVI:
        return is_existing
    if description.exists_fn(device):
        return True
    return description.keep_existing and is_existing


def _device_sensors(device, existing_keys: set[str]) -> list[MyenergiSensorDescription]:
    """Return the sensors of one device.

    existing_keys are the sensors Home Assistant already has for this device.
    """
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
        descriptions.append(_clamp(3, keep_existing=True))
    if device.kind == ZAPPI:
        descriptions += ZAPPI_SENSORS
    elif device.kind == EDDI:
        descriptions += EDDI_SENSORS
    elif device.kind == LIBBI:
        descriptions += LIBBI_SENSORS
    return [
        description
        for description in descriptions
        if _has_sensor(device, description, existing_keys)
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
    sensors.append(MyenergiHousePowerSensor(coordinator, entry, HOUSE_POWER))
    sensors += [
        MyenergiEnergyFromPowerSensor(coordinator, entry, description)
        for description in (HOME_ENERGY, HOUSE_ENERGY)
    ]
    registry = er.async_get(hass)
    registered = {
        registry_entry.unique_id
        for registry_entry in er.async_entries_for_config_entry(
            registry, entry.entry_id
        )
    }
    for device in all_devices:
        prefix = f"{entry.entry_id}-{device.serial_number}-"
        existing_keys = {
            unique_id.removeprefix(prefix)
            for unique_id in registered
            if unique_id.startswith(prefix)
        }
        sensors += [
            MyenergiSensor(coordinator, device, entry, description)
            for description in _device_sensors(device, existing_keys)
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
        """The myenergi account: its data needs the app login, not the hub."""
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.config_entry.entry_id}-account")},
            translation_key="account",
            translation_placeholders={"site": self._site_name},
            model="Account",
            manufacturer="myenergi",
            entry_type=DeviceEntryType.SERVICE,
        )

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
    def native_unit_of_measurement(self):
        """The tariff is taken to be in the currency set in Home Assistant."""
        return f"{self.hass.config.currency}/kWh"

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
        return main_unit(band.get("price"))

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


class MyenergiHousePowerSensor(MyenergiHubSensor):
    """Power used by everything except the Zappi, Eddi and Libbi."""

    @property
    def native_value(self) -> int | None:
        """Return the house power in W."""
        return self.coordinator.house_power


class MyenergiEnergyFromPowerSensor(MyenergiHubSensor, RestoreEntity):
    """Today's energy, estimated by adding up power over time (a Riemann sum).

    Each update adds the average of the last two power readings times the time
    between them.
    """

    # Unknown until the first power reading of the day
    _energy: float | None = None
    _power: float | None = None
    _read_at: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Continue with today's total after a restart."""
        await super().async_added_to_hass()
        self._attr_last_reset = dt_util.as_utc(dt_util.start_of_local_day())
        last_data = await self.async_get_last_extra_data()
        saved = last_data.as_dict() if last_data else {}
        if saved.get("last_reset") == self._attr_last_reset.isoformat():
            self._energy = saved.get("energy")
        self._add_reading()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Add the energy since the last reading."""
        if self.coordinator.last_update_success:
            self._add_reading()
        super()._handle_coordinator_update()

    def _add_reading(self) -> None:
        now = dt_util.utcnow()
        start_of_day = dt_util.as_utc(dt_util.start_of_local_day())
        power = self.entity_description.value_fn(self.coordinator)
        if start_of_day != self._attr_last_reset:
            self._attr_last_reset = start_of_day
            self._energy = None
        if power is None:
            return
        if self._energy is None:
            self._energy = 0.0
        if self._read_at is not None and now - self._read_at <= MAX_READING_GAP:
            # After midnight only the part of the new day counts
            hours = (now - max(self._read_at, start_of_day)) / timedelta(hours=1)
            self._energy += (self._power + power) / 2 * hours / 1000
        self._power = power
        self._read_at = now

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Save the total, also when the sensor is unavailable."""
        return RestoredExtraData(
            {"energy": self._energy, "last_reset": self._attr_last_reset.isoformat()}
        )

    @property
    def native_value(self) -> float | None:
        """Return today's energy in kWh."""
        return None if self._energy is None else round(self._energy, 3)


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
    def device_info(self):
        """Give the external clamps their own device, connected via this one."""
        if not _is_external_clamp(self.device, self.entity_description):
            return super().device_info
        serial = self.device.serial_number
        return DeviceInfo(
            identifiers={(DOMAIN, f"{serial}-clamps")},
            translation_key="clamps",
            translation_placeholders={"device": self.device.name},
            model="CT clamps",
            manufacturer="myenergi",
            # Registered already: COMMON_SENSORS starts with a sensor of the device
            **connected_via(self.hass, self.config_entry.entry_id, (DOMAIN, serial)),
        )

    @property
    def available(self) -> bool:
        """Keep "Last seen" readable for a device that stopped reporting."""
        if self.entity_description.key == "device_data_timestamp":
            return self.coordinator.last_update_success
        return super().available

    @property
    def native_value(self):
        """Return the value of the sensor, or None (unknown) when it is missing."""
        value_fn = self.entity_description.value_fn or operator.attrgetter(
            self.entity_description.key
        )
        return value_fn(self.device)

    @property
    def last_reset(self) -> datetime | None:
        """Tell when a net counter started at zero; the others never go down."""
        if self.state_class == SensorStateClass.TOTAL:
            return self.coordinator.history_start
        return None


class ZappiLastErrorSensor(MyenergiEntity, SensorEntity, RestoreEntity):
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

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Save what a restart needs, also while the sensor is unavailable."""
        return RestoredExtraData(
            {
                "error": self._attr_native_value,
                "time": self._error_time and self._error_time.isoformat(),
                "active_fault": self._active_fault,
            }
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last error, and listen to the clear button."""
        await super().async_added_to_hass()
        if data := await self.async_get_last_extra_data():
            last = data.as_dict()
            self._attr_native_value = last["error"]
            self._error_time = last["time"] and dt_util.parse_datetime(last["time"])
            self._active_fault = last["active_fault"]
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
