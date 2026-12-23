"""Test Import Price in the Home Assistant Energy dashboard.

The dashboard's cost sensor multiplies the energy used by the price sensor's
state. It reads only the energy part of the price unit (the `kWh` in
`p/kWh`) and ignores the currency, so a price in pence gives a cost 100 times
too high.
"""

from datetime import timedelta
from functools import partial
from inspect import signature

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.energy import async_get_manager
from homeassistant.components.energy.data import GridSourceType
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.components.recorder.tasks import StatisticsTask
from homeassistant.components.recorder.util import session_scope
from homeassistant.components.sensor.recorder import update_statistics_issues
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from . import create_mock_myenergi_config_entry
from . import get_entity_id
from .account_api import AccountApi
from .const import MOCK_APP_CONFIG
from .test_sensor import ALL_DAYS_AT_36_PENCE

ENERGY = "sensor.grid_import_total"


@pytest.fixture(name="auto_enable_custom_integrations", autouse=True)
def auto_enable_custom_integrations(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """Start the recorder before `hass`, which it requires (replaces conftest)."""


def _grid_source(price_id: str) -> dict:
    """A grid connection in the Energy preferences of this Home Assistant."""
    flow = {
        "stat_energy_from": ENERGY,
        "stat_cost": None,
        "entity_energy_price": price_id,
        "number_energy_price": None,
    }
    # Older releases list the import and export meters of the grid separately.
    if "flow_from" in GridSourceType.__annotations__:
        return {
            "type": "grid",
            "flow_from": [flow],
            "flow_to": [],
            "cost_adjustment_day": 0,
        }
    return {
        "type": "grid",
        **flow,
        "stat_energy_to": None,
        "stat_compensation": None,
        "entity_energy_price_export": None,
        "number_energy_price_export": None,
    }


@pytest.mark.parametrize(
    ("options", "cost"),
    [
        pytest.param({}, 36.0 * 10, id="pence-is-100-times-too-high"),
        pytest.param({"price_unit": "main"}, 0.36 * 10, id="pounds-per-kwh"),
    ],
)
async def test_energy_dashboard_cost(
    hass: HomeAssistant,
    mock_myenergi: None,
    account_api: AccountApi,
    options: dict,
    cost: float,
) -> None:
    """10 kWh at 36p costs 3.60 pounds, and only the pounds unit shows that."""
    hass.config.currency = "GBP"
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(
        hass, data=MOCK_APP_CONFIG, options=options
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    price_id = get_entity_id(
        hass, "sensor", f"{entry.entry_id}-{MOCK_APP_CONFIG['username']}-import_price"
    )

    attributes = {"unit_of_measurement": "kWh", "state_class": "total_increasing"}
    hass.states.async_set(ENERGY, "100", attributes)
    assert await async_setup_component(hass, "energy", {})
    await (await async_get_manager(hass)).async_update(
        {"energy_sources": [_grid_source(price_id)]}
    )
    await hass.async_block_till_done()
    hass.states.async_set(ENERGY, "110", attributes)
    await hass.async_block_till_done()

    cost_state = hass.states.get(hass.data["energy"]["cost_sensors"][ENERGY])
    assert float(cost_state.state) == pytest.approx(cost)


async def _compile_statistics(hass: HomeAssistant, freezer) -> None:
    """Compile the statistics of the current 5 minutes, then move on 5 minutes."""
    now = dt_util.utcnow()
    start = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    get_instance(hass).queue_task(StatisticsTask(start, False))
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    freezer.tick(timedelta(minutes=5))
    await hass.async_block_till_done()


async def test_switching_price_unit_leaves_a_units_changed_repair(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    recorder_mock,
    mock_myenergi: None,
    account_api: AccountApi,
) -> None:
    """Old p/kWh statistics are kept, and the Repairs page flags the unit change.

    Home Assistant cannot convert pence to pounds, so it stops compiling new
    statistics for the sensor until the user deletes or keeps the old ones.
    """
    hass.config.currency = "GBP"
    freezer.move_to("2026-12-23 10:00:30+00:00")
    account_api.schedules = ALL_DAYS_AT_36_PENCE
    entry = create_mock_myenergi_config_entry(hass, data=MOCK_APP_CONFIG)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    price_id = get_entity_id(
        hass, "sensor", f"{entry.entry_id}-{MOCK_APP_CONFIG['username']}-import_price"
    )
    await _compile_statistics(hass, freezer)

    async def stored_unit() -> str:
        metadata = await get_instance(hass).async_add_executor_job(
            partial(get_metadata, hass, statistic_ids={price_id})
        )
        return metadata[price_id][1]["unit_of_measurement"]

    async def repair_issue():
        # What the Repairs page asks the recorder to do.
        parameters = signature(update_statistics_issues).parameters

        def check() -> None:
            with session_scope(hass=hass, read_only=True) as session:
                # Newer releases also take the units set on each entity.
                extra = [{}] if "custom_units_for_entities" in parameters else []
                update_statistics_issues(hass, session, *extra)

        await get_instance(hass).async_add_executor_job(check)
        await hass.async_block_till_done()
        return ir.async_get(hass).async_get_issue("sensor", f"units_changed_{price_id}")

    assert await stored_unit() == "p/kWh"
    assert await repair_issue() is None

    hass.config_entries.async_update_entry(entry, options={"price_unit": "main"})
    await hass.async_block_till_done()
    await _compile_statistics(hass, freezer)

    assert hass.states.get(price_id).attributes["unit_of_measurement"] == "GBP/kWh"
    assert await stored_unit() == "p/kWh"
    issue = await repair_issue()
    assert issue is not None
    assert issue.translation_placeholders["metadata_unit"] == "p/kWh"
    assert issue.translation_placeholders["state_unit"] == "GBP/kWh"
