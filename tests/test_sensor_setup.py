"""The Effective Battery Reserve shows what the control manager says holds."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ef_powerocean_hybrid import const, sensor
from custom_components.ef_powerocean_hybrid.battery_directions import DIRECTION_KEYS
from custom_components.ef_powerocean_hybrid.battery_flows import FLOW_KEYS
from custom_components.ef_powerocean_hybrid.models import (
    DeviceIdentity,
    InverterModel,
    ReserveSource,
)
from custom_components.ef_powerocean_hybrid.runtime import HybridData
from custom_components.ef_powerocean_hybrid.telemetry import (
    TelemetryData,
    calculate_derived_values,
)


async def effective_reserve(hass, reserve_in_force):
    control = SimpleNamespace(
        reserve_native=False, reserve_in_force=reserve_in_force, status=None
    )
    coordinator = SimpleNamespace(
        control=control,
        data={},
        inverter_model=InverterModel.POWEROCEAN_THREE_PHASE,
        identity=DeviceIdentity(),
        limits={const.CONF_BATTERY_COUNT: 1},
        connected=True,
        last_update_success=True,
    )
    entry = MockConfigEntry(domain=const.DOMAIN, entry_id="entry")
    entry.add_to_hass(hass)
    entry.runtime_data = HybridData(modbus=cast(Any, coordinator))
    added: list = []
    await sensor.async_setup_entry(hass, entry, cast(AddEntitiesCallback, added.extend))
    return next(
        entity
        for entity in added
        if entity._definition.key == const.EFFECTIVE_RESERVE_SENSOR.key
    )


async def test_the_sensor_shows_the_reserve_in_force(hass) -> None:
    entity = await effective_reserve(hass, (30.0, ReserveSource.BATTERY_RESERVE))

    assert entity.native_value == 30.0
    assert entity.extra_state_attributes == {"source": "battery_reserve"}


async def test_nothing_known_is_unknown_not_zero(hass) -> None:
    entity = await effective_reserve(hass, (None, None))

    assert entity.native_value is None
    assert entity.extra_state_attributes == {"source": None}


async def test_a_modbus_only_entry_has_the_flow_sensors(hass) -> None:
    """The flows come from Modbus alone when there is no cloud."""
    coordinator = SimpleNamespace(
        control=SimpleNamespace(
            reserve_native=False, reserve_in_force=(None, None), status=None
        ),
        data={},
        inverter_model=InverterModel.POWEROCEAN_THREE_PHASE,
        identity=DeviceIdentity(),
        limits={const.CONF_BATTERY_COUNT: 1},
        connected=True,
        last_update_success=True,
    )
    entry = MockConfigEntry(domain=const.DOMAIN, entry_id="flows")
    entry.add_to_hass(hass)
    entry.runtime_data = HybridData(modbus=cast(Any, coordinator))
    added: list = []

    await sensor.async_setup_entry(hass, entry, cast(AddEntitiesCallback, added.extend))

    flows = {
        entity._definition.key: entity._definition
        for entity in added
        if entity._definition.key in FLOW_KEYS
    }
    assert set(flows) == set(FLOW_KEYS)
    assert {definition.unit for definition in flows.values()} == {"W"}


async def _modbus_sensors(
    hass,
    counter_source: str,
    model: InverterModel = InverterModel.POWEROCEAN_SINGLE_PHASE,
) -> list:
    coordinator = SimpleNamespace(
        control=SimpleNamespace(
            reserve_native=False, reserve_in_force=(None, None), status=None
        ),
        data={},
        inverter_model=model,
        identity=DeviceIdentity(),
        limits={const.CONF_BATTERY_COUNT: 1},
        connected=True,
        last_update_success=True,
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        entry_id=f"{counter_source}_{model.value}",
        data={const.CONF_COUNTER_SOURCE: counter_source},
    )
    entry.add_to_hass(hass)
    entry.runtime_data = HybridData(modbus=cast(Any, coordinator))
    added: list = []
    await sensor.async_setup_entry(hass, entry, cast(AddEntitiesCallback, added.extend))
    return added


DIRECTION_ENERGY = {
    *DIRECTION_KEYS,
    "bat_charged_from_grid_today",
    "bat_charged_from_solar_today",
    "bat_discharged_to_house_today",
    "bat_discharged_to_grid_today",
}


def test_the_direction_energy_keys_are_the_splitters() -> None:
    assert set(DIRECTION_KEYS) <= const.DIRECTION_ENERGY_KEYS
    assert const.DIRECTION_ENERGY_KEYS == DIRECTION_ENERGY


async def test_the_direction_energy_sensors_exist_with_modbus_counters(hass) -> None:
    added = await _modbus_sensors(hass, "modbus")

    directions = [e for e in added if e._definition.key in DIRECTION_ENERGY]

    assert {e._definition.key for e in directions} == DIRECTION_ENERGY
    for entity in directions:
        assert entity.native_unit_of_measurement == "kWh", entity._definition.key
        assert entity.state_class == "total_increasing", entity._definition.key


async def test_no_direction_energy_on_an_entry_counting_from_the_cloud(hass) -> None:
    added = await _modbus_sensors(hass, "cloud")

    assert not {e._definition.key for e in added} & DIRECTION_ENERGY
    assert "bat_charged_total" in {e._definition.key for e in added}


async def test_ocean_2_plus_uses_configured_export_cap_and_omits_effective(
    hass,
) -> None:
    """Register 40609 holds a voltage on Ocean 2 Plus, not the export cap (#144)."""
    model = InverterModel.OCEAN_2_PLUS_SINGLE_PHASE
    added = await _modbus_sensors(hass, "modbus", model=model)
    keys = {entity._definition.key for entity in added}

    assert const.FEED_IN_POWER_MAX_EFFECTIVE_KEY not in keys
    assert const.FEED_IN_POWER_MAX_KEY in keys

    derived = calculate_derived_values(
        TelemetryData.from_mapping(
            {
                "feed_in_power_max_setting": 0.0,
                "feed_in_power_max_effective": 82796.0,
            }
        ),
        calculate_solar_power=False,
        startup_voltage=model.traits.startup_voltage,
        reports_effective_feed_cap=model.traits.reports_effective_feed_cap,
    )
    assert derived[const.FEED_IN_POWER_MAX_KEY] == 0.0


async def test_solar_surplus_sensor_is_set_up_and_derived_from_solar_and_house(
    hass,
) -> None:
    added = await _modbus_sensors(hass, "modbus")
    surplus = next(e for e in added if e._definition.key == "solar_surplus")

    assert surplus.native_unit_of_measurement == "W"
    assert const.DERIVED_FROM["solar_surplus"] == frozenset(
        {"solar_power", "house_power"}
    )


async def test_a_disabled_number_keeps_its_read_only_sensor(hass) -> None:
    keys = {entity._definition.key for entity in await _modbus_sensors(hass, "modbus")}

    # The breaker number starts disabled, so the sensor is what shows the value.
    assert "breaker_capacity" in keys
    # The LED number is enabled and shows the value itself.
    assert "device_led_brightness" not in keys
