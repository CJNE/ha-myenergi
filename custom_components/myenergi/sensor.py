"""Sensor platform for myenergi."""

import operator
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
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
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.restore_state import RestoredExtraData
from homeassistant.helpers.restore_state import RestoreEntity
from pymyenergi import CT_BATTERY
from pymyenergi import CT_LOAD
from pymyenergi import EDDI
from pymyenergi import HARVI
from pymyenergi import LIBBI
from pymyenergi import ZAPPI
from pymyenergi.eddi import STATES as EDDI_STATES
from pymyenergi.libbi import STATES as LIBBI_STATES
from pymyenergi.tariff import Price
from pymyenergi.zappi import PLUG_STATES
from pymyenergi.zappi import STATES as ZAPPI_STATES
from pymyenergi.zappi import ZSH_STATUS

from .const import DOMAIN
from .const import LIBBI_USABLE_CAPACITY_FACTOR
from .entity import MyenergiEntity
from .entity import MyenergiHub
from .entity import MyenergiTariffEntity
from .entity import clear_last_error_signal
from .entity import connected_via
from .entity import last_seen
from .tariff import join_periods
from .tariff import main_unit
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

    The functions get the pymyenergi device, or the coordinator for hub sensors.
    """

    # Reads the value; by default the attribute named like the key
    value_fn: Callable[[Any], Any] | None = None
    # Whether to create the sensor at all
    exists_fn: Callable[[Any], bool] = lambda _: True
    # Keep a sensor an older version created, even if exists_fn now says no
    keep_existing: bool = False
    # The type of the clamps that a total adds up, such as "ct_grid"
    clamp_type_fn: Callable[[Any], str] | None = None
    # For names that include a clamp or probe name from the device
    name_fn: Callable[[Any], str] | None = None
    # Energy from the cloud totals, and whether those are complete enough for it
    balance_fn: Callable[[Any], float | None] | None = None
    has_balance_fn: Callable[[Any], bool] = lambda _: False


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


def _green_energy() -> MyenergiSensorDescription:
    """The cloud's green energy, off by default: it can include grid energy."""
    return _energy(
        "energy_green", "Green energy today", entity_registry_enabled_default=False
    )


def _clamp_type(name: str) -> str:
    """A clamp type inside a name: "Internal Load" reads "internal load"."""
    # Clamps measure AC, so only DC is named. Abbreviations keep their capitals
    words = [word for word in name.split() if word != "AC"]
    return " ".join(word if word.isupper() else word.lower() for word in words)


def _ct_group_label(key: str) -> str:
    """The start of a clamp total's name: "ct_internal_load" is "Internal load"."""
    # Clamps measure AC, so only DC is named
    words = key.removeprefix("ct_").removeprefix("ac_").split("_")
    label = " ".join(word.upper() if word in ("dc", "dcpv") else word for word in words)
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
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda device: getattr(device, f"ct{number}").name != "None",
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
    """An Eddi temperature probe; pymyenergi gives -1 when there is none."""

    def value(device) -> int | None:
        temperature = getattr(device, f"temp_{number}")
        return None if temperature == -1 else temperature

    return MyenergiSensorDescription(
        key=f"temp_{number}",
        name_fn=lambda device: f"{getattr(device, f'temp_name_{number}')} temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=0,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:thermometer",
        value_fn=value,
        exists_fn=lambda device: value(device) is not None,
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


def _ct_group_power(key: str, kind: str) -> MyenergiSensorDescription:
    """The total power of all clamps of one type."""
    name = f"{_ct_group_label(key)} power"
    if key == "ct_internal_load":
        # What the device itself uses; a Libbi also gives power back
        name = "Battery power" if kind == LIBBI else "Charge power"
    return _power(
        f"power-{key}",
        name,
        icon=None,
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
        value_fn=lambda device: device.history_data.get(key),
        clamp_type_fn=lambda _: key,
    )


def _grid_export(coordinator) -> int | None:
    """Return the power going to the grid, or None without a reading."""
    grid = coordinator.client.power_grid
    return None if grid is None else abs(min(0, grid))


def _grid_import(coordinator) -> int | None:
    """Return the power coming from the grid, or None without a reading."""
    grid = coordinator.client.power_grid
    return None if grid is None else max(0, grid)


def _grid_net_energy(coordinator) -> float | None:
    """Return import minus export of today, or None when one is missing."""
    imported = coordinator.client.energy_imported
    exported = coordinator.client.energy_exported
    if imported is None or exported is None:
        return None
    net: float = round(imported - exported, 3)
    return net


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
    _power("power_grid", "Grid power"),
    _power(
        "power_export",
        "Grid export power",
        value_fn=_grid_export,
    ),
    _power(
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
    _green_energy(),
    _energy("energy_generated", "Solar generation energy today"),
    _power("power_generation", "Solar generation power"),
    _power(
        "power_charging",
        "Total charging power",
        exists_fn=lambda coordinator: CT_LOAD in coordinator.client.get_power_totals(),
    ),
    _power(
        "power_battery",
        "Battery power",
        exists_fn=lambda coordinator: (
            CT_BATTERY in coordinator.client.get_power_totals()
        ),
    ),
    _power("consumption_home", "Home power"),
    # Home power with corrections, see house.py
    _power(
        "house_power",
        "House power (corrected)",
        value_fn=lambda coordinator: coordinator.house.power,
    ),
)

GRID_NET_ENERGY = _energy(
    "energy_grid",
    "Grid net energy today",
    # Goes down while you export
    state_class=SensorStateClass.TOTAL,
    value_fn=_grid_net_energy,
)

# Energy that myenergi does not count: the balance of the totals it does count,
# or else added up from this value, the power
HOME_ENERGY = _energy(
    "energy_home",
    "Home energy today",
    # Home power can be negative for a moment, so the energy can go down
    state_class=SensorStateClass.TOTAL,
    value_fn=lambda coordinator: coordinator.client.consumption_home,
    balance_fn=lambda coordinator: coordinator.house.home_energy,
    has_balance_fn=lambda coordinator: coordinator.house.has_home_energy_balance,
)
HOUSE_ENERGY = _energy(
    "energy_house",
    "House energy today (corrected)",
    state_class=SensorStateClass.TOTAL,
    value_fn=lambda coordinator: coordinator.house.power,
    balance_fn=lambda coordinator: coordinator.house.energy,
    has_balance_fn=lambda coordinator: coordinator.house.has_energy_balance,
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
        value_fn=last_seen,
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

# What became of the last command, also one from the myenergi app. A Harvi takes none.
LAST_COMMAND = _status(
    "cmt",
    ["Sending", "Done", "Failed"],
    key="command_status",
    name="Last command",
    entity_category=EntityCategory.DIAGNOSTIC,
)

ZAPPI_EDDI_SENSORS = (
    _energy("energy_total", "Charge energy today"),
    _green_energy(),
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
    _energy("charge_added", "Charge energy session"),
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
    _energy("consumed_session", "Charge energy session"),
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


def _libbi_charge_power(libbi) -> int | None:
    """Return the power going into the battery, or None without a reading."""
    power = libbi.ct_groups.get("ct_internal_load")
    return None if power is None else max(0, power)


def _libbi_discharge_power(libbi) -> int | None:
    """Return the power coming out of the battery, or None without a reading."""
    power = libbi.ct_groups.get("ct_internal_load")
    return None if power is None else max(0, -power)


def _libbi_usable_capacity(libbi) -> float | None:
    """Return the capacity you can use in kWh, or None without a battery size."""
    battery_size: float | None = libbi.battery_size
    if not battery_size:
        return None
    return round(battery_size * LIBBI_USABLE_CAPACITY_FACTOR, 1)


def _has_own_clamp(device) -> bool:
    """Whether the device sends its own power."""
    return "ct_internal_load" in device.ct_keys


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
    # For the battery capacity in the Energy dashboard
    MyenergiSensorDescription(
        key="usable_battery_capacity",
        name="Usable battery capacity",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_libbi_usable_capacity,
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
    _power(
        "battery_charge_power",
        "Battery charge power",
        value_fn=_libbi_charge_power,
        exists_fn=_has_own_clamp,
    ),
    _power(
        "battery_discharge_power",
        "Battery discharge power",
        value_fn=_libbi_discharge_power,
        exists_fn=_has_own_clamp,
    ),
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
    "grid_import",
    "grid_export",
    "generated",
)

# Clamps that measure the device itself, or nothing
OWN_CLAMP_TYPES = ("ct_internal_load", "ct_dcpv", "ct_none")


def _is_external_clamp(device, description: MyenergiSensorDescription) -> bool:
    """Whether a clamp total is about a wire elsewhere in the house.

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
    descriptions = [
        *COMMON_SENSORS,
        *(_ct_group_power(key, device.kind) for key in device.ct_keys),
    ]
    if device.kind in (ZAPPI, EDDI):
        descriptions += ZAPPI_EDDI_SENSORS
        # Existing ones only: the hourly history has no energy per clamp, so they
        # are unknown, except for the grid, which the hub has too
        descriptions += [
            _ct_group_energy(key) for key in device.ct_keys if key in existing_keys
        ]
    if device.kind in (ZAPPI, EDDI, HARVI):
        descriptions.append(_clamp(3, keep_existing=True))
    if device.kind in (ZAPPI, EDDI, LIBBI):
        descriptions.append(LAST_COMMAND)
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
    sensors: list[SensorEntity] = [
        MyenergiHubSensor(coordinator, entry, description)
        for description in HUB_SENSORS
        if description.exists_fn(coordinator)
    ]
    sensors += [
        MyenergiHubNetEnergySensor(coordinator, entry, GRID_NET_ENERGY),
        MyenergiBalanceEnergySensor(coordinator, entry, HOME_ENERGY),
        MyenergiBalanceEnergySensor(coordinator, entry, HOUSE_ENERGY),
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
        account = (tariff_coordinator, entry, hub_serial, site_name)
        sensors += [
            EnergySupplierSensor(*account, "energy_supplier"),
            EnergyTariffSensor(*account, "energy_tariff"),
            ImportPriceSensor(*account),
            PeriodPriceSensor(*account, "next_price", _next_price),
            PeriodPriceSensor(*account, "lowest_price_today", _lowest_price),
            PeriodPriceSensor(*account, "highest_price_today", _highest_price),
            AveragePriceSensor(*account, "average_price_today"),
        ]

    async_add_devices(sensors)


class MyenergiTariffSensor(MyenergiTariffEntity, SensorEntity):
    """A sensor of the account tariff."""

    @property
    def _provider(self):
        return (self.coordinator.data or {}).get("provider") or {}

    @property
    def _schedules(self):
        return (self.coordinator.data or {}).get("schedules") or []


class EnergySupplierSensor(MyenergiTariffSensor):
    """The electricity supplier set on the myenergi account."""

    _attr_icon = "mdi:transmission-tower"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self._provider.get("energyProvider")


class EnergyTariffSensor(MyenergiTariffSensor):
    """The tariff set on the myenergi account, with its price schedule."""

    _attr_icon = "mdi:cash-clock"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self._provider.get("tariffName")

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        provider = self._provider
        return {
            "integration": DOMAIN,
            "tariff_type": (
                tariff_kind(provider, self._schedules) if provider else None
            ),
            "country": provider.get("country"),
        }


# Days of prices read around today, so that a period has its real start and end
DAYS_BEFORE = 7
DAYS_AFTER = 8
# A period this long never changes price: every schedule repeats each week
NEVER_CHANGES = timedelta(days=8)


def _periods(coordinator, now: datetime) -> list[Price]:
    """The price periods around today."""
    return join_periods(
        [
            price
            for offset in range(-DAYS_BEFORE, DAYS_AFTER + 1)
            for price in coordinator.prices(now.date() + timedelta(days=offset))
        ]
    )


def _periods_today(coordinator, now: datetime) -> list[Price]:
    """The price periods of which any part is today."""
    start = dt_util.start_of_local_day(now)
    end = dt_util.start_of_local_day(now.date() + timedelta(days=1))
    return [p for p in _periods(coordinator, now) if p.start < end and p.end > start]


def _current_price(coordinator, now: datetime) -> Price | None:
    """The price period of now."""
    periods = _periods(coordinator, now)
    return next((p for p in periods if p.start <= now < p.end), None)


def _next_price(coordinator, now: datetime) -> Price | None:
    """The first price period that has not started yet."""
    return next((p for p in _periods(coordinator, now) if p.start > now), None)


def _current_or_next(periods: list[Price], now: datetime) -> Price | None:
    """The first period that has not ended, else the last one of the day."""
    if not periods:
        return None
    return next((p for p in periods if p.end > now), periods[-1])


def _lowest_price(coordinator, now: datetime) -> Price | None:
    """Today's cheapest price period."""
    periods = _periods_today(coordinator, now)
    lowest = min((p.value for p in periods), default=None)
    return _current_or_next([p for p in periods if p.value == lowest], now)


def _highest_price(coordinator, now: datetime) -> Price | None:
    """Today's most expensive price period."""
    periods = _periods_today(coordinator, now)
    highest = max((p.value for p in periods), default=None)
    return _current_or_next([p for p in periods if p.value == highest], now)


class MyenergiPriceSensor(MyenergiTariffSensor):
    """A price per kWh."""

    _attr_icon = "mdi:cash"

    @property
    def native_unit_of_measurement(self):
        """The tariff is taken to be in the currency set in Home Assistant."""
        return f"{self.hass.config.currency}/kWh"


class PeriodPriceSensor(MyenergiPriceSensor):
    """The price of one period, with its start and end as attributes."""

    def __init__(
        self,
        coordinator,
        config_entry,
        hub_serial,
        site_name,
        key: str,
        price_fn: Callable[[Any, datetime], Price | None],
    ):
        super().__init__(coordinator, config_entry, hub_serial, site_name, key)
        self._price_fn = price_fn

    @property
    def _price(self) -> Price | None:
        return self._price_fn(self.coordinator, dt_util.now())

    @property
    def native_value(self):
        """Return the state of the sensor."""
        price = self._price
        return None if price is None else main_unit(price.value)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        price = self._price
        if price and price.end - price.start >= NEVER_CHANGES:
            price = None
        return {
            "integration": DOMAIN,
            "start": price.start.isoformat() if price else None,
            "end": price.end.isoformat() if price else None,
        }


class AveragePriceSensor(MyenergiPriceSensor):
    """The average price of today's half hours."""

    @property
    def _prices(self) -> list[Price]:
        return self.coordinator.prices(dt_util.now().date())

    @property
    def native_value(self):
        """Return the state of the sensor."""
        prices = self._prices
        if not prices:
            return None
        return main_unit(sum(price.value for price in prices) / len(prices))

    @property
    def extra_state_attributes(self):
        """Return the day the average is of."""
        today = dt_util.now().date()
        start = dt_util.start_of_local_day(today)
        end = dt_util.start_of_local_day(today + timedelta(days=1))
        known = bool(self._prices)
        return {
            "integration": DOMAIN,
            "start": start.isoformat() if known else None,
            "end": end.isoformat() if known else None,
        }


class ImportPriceSensor(PeriodPriceSensor):
    """The import price in effect now."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, config_entry, hub_serial, site_name):
        super().__init__(
            coordinator,
            config_entry,
            hub_serial,
            site_name,
            "import_price",
            _current_price,
        )

    @callback
    def _handle_slot_boundary(self, _now):
        super()._handle_slot_boundary(_now)
        # No price for this half hour and no schedule: ask again now, for
        # example after midnight when tomorrow's prices were not out yet
        if not self._schedules and self._price is None:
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
        if self.entity_description.value_fn:
            return self.entity_description.value_fn(self.coordinator)
        return getattr(self.coordinator.client, self.entity_description.key)


class MyenergiHubNetEnergySensor(MyenergiHubSensor):
    """An energy total of the site that can go down, such as import - export."""

    @property
    def last_reset(self) -> datetime | None:
        """Tell when the total started at zero."""
        start: datetime | None = self.coordinator.history_start
        return start


class MyenergiEnergyFromPowerSensor(MyenergiHubSensor, RestoreEntity):
    """Today's energy, estimated by adding up power over time (a Riemann sum).

    Each update adds the average of the last two power readings times the time
    between them.
    """

    _attr_last_reset: datetime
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
        # The hub sensor's value is the power; this class shows the energy
        power = super().native_value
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


class MyenergiBalanceEnergySensor(MyenergiEnergyFromPowerSensor):
    """Today's energy as the balance of the cloud totals.

    Where the totals miss a part, the power is added up instead.
    """

    @property
    def native_value(self) -> float | None:
        """Return today's energy in kWh."""
        description = self.entity_description
        if description.balance_fn is None or not description.has_balance_fn(
            self.coordinator
        ):
            return super().native_value
        energy = description.balance_fn(self.coordinator)
        return None if energy is None else round(energy, 3)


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
        """Give the totals of external clamps their own device, connected via this one."""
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
            start: datetime | None = self.device.history_start
            return start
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
        attrs: dict[str, Any] = super().extra_state_attributes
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
