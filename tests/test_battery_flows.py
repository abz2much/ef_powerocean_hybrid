"""The energy flows calculated from Modbus power."""

from __future__ import annotations

import pytest

from custom_components.ef_powerocean_hybrid.battery_flows import FLOW_KEYS, modbus_flows


def test_flows_split_import_into_house_and_battery() -> None:
    flows = modbus_flows(solar=0.0, grid=1883.0, battery=1394.0)

    assert flows["grid_to_battery"] == pytest.approx(1394.0)
    assert flows["grid_to_house"] == pytest.approx(489.0)
    assert flows["battery_to_grid"] == 0.0


def test_solar_charges_the_battery_before_export() -> None:
    flows = modbus_flows(solar=3000.0, grid=-500.0, battery=1500.0)

    assert flows["solar_to_house"] == pytest.approx(1000.0)
    assert flows["solar_to_battery"] == pytest.approx(1500.0)
    assert flows["solar_to_grid"] == pytest.approx(500.0)


@pytest.mark.parametrize("missing", ("solar", "grid", "battery"))
def test_a_missing_input_makes_every_flow_missing(missing: str) -> None:
    inputs: dict[str, float | None] = {"solar": 100.0, "grid": 200.0, "battery": -300.0}
    inputs[missing] = None

    assert set(modbus_flows(**inputs).values()) == {None}


def test_the_keys_are_the_catalogue_flows() -> None:
    assert set(modbus_flows(0.0, 0.0, 0.0)) == set(FLOW_KEYS)
    assert set(FLOW_KEYS) == {
        "battery_to_grid",
        "battery_to_house",
        "grid_to_battery",
        "grid_to_house",
        "solar_to_battery",
        "solar_to_grid",
        "solar_to_house",
    }
