"""Grid Power Import and Export: Grid Power split into two always-positive values.

Grid Power is positive while importing and negative while exporting. The split
rounds Grid Power first, so import minus export is always what Grid Power shows.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ef_powerocean_hybrid import const
from custom_components.ef_powerocean_hybrid.const import SENSOR_MAP
from custom_components.ef_powerocean_hybrid.sensor import EcoflowSensor
from custom_components.ef_powerocean_hybrid.telemetry import (
    TelemetryData,
    calculate_derived_values,
)


def _split(grid_power: float | None) -> tuple[Any, Any]:
    calculated = calculate_derived_values(
        TelemetryData(grid_power=grid_power),
        calculate_solar_power=False,
        startup_voltage=0,
    )
    return calculated["grid_power_import"], calculated["grid_power_export"]


@pytest.mark.parametrize(
    ("grid_power", "imported", "exported"),
    (
        (1234.4, 1234, 0),
        (1234.6, 1235, 0),
        (-567.6, 0, 568),
        (-567.4, 0, 567),
        (0.0, 0, 0),
    ),
)
def test_grid_power_splits_into_import_and_export(
    grid_power: float, imported: int, exported: int
) -> None:
    assert _split(grid_power) == (imported, exported)


@pytest.mark.parametrize("grid_power", (-0.4, -0.0, 0.4))
def test_a_reading_that_rounds_to_zero_is_never_minus_zero(
    grid_power: float,
) -> None:
    for value in _split(grid_power):
        assert value == 0
        assert math.copysign(1, value) == 1


def test_no_grid_power_reading_is_no_import_or_export() -> None:
    assert _split(None) == (None, None)


def _definition(key: str) -> Any:
    return next(d for d in SENSOR_MAP if d.key == key)


@pytest.mark.parametrize("key", ("grid_power_import", "grid_power_export"))
def test_the_sensors_are_power_in_watts_with_a_measurement(key: str) -> None:
    definition = _definition(key)

    assert definition.unit == "W"
    assert definition.device_class == "power"
    assert definition.state_class == "measurement"
    assert definition.entity_category is None


@pytest.mark.parametrize("key", ("grid_power_import", "grid_power_export"))
@pytest.mark.parametrize(
    ("distrusted", "available"),
    ((frozenset(), True), (frozenset({"grid_power"}), False)),
)
async def test_the_split_is_unavailable_while_grid_power_is_distrusted(
    hass,  # noqa: ARG001 - sets up the Home Assistant test harness
    key: str,
    distrusted: frozenset[str],
    available: bool,
) -> None:
    coordinator = SimpleNamespace(
        data={"grid_power": -500.0, key: 0},
        last_update_success=True,
        connected=True,
        status=None,
        control=SimpleNamespace(
            status=None,
            reading_checks=SimpleNamespace(distrusted=distrusted),
        ),
    )
    entry = MockConfigEntry(domain=const.DOMAIN, entry_id="entry")
    entity = EcoflowSensor(cast(Any, coordinator), entry, _definition(key))

    assert entity.available is available
