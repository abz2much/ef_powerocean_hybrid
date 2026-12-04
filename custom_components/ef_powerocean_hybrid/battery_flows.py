"""The energy flows between solar, battery, grid and house, from Modbus power.

The same calculation as the cloud's flows (cloud/flows.py), from the Modbus
readings: grid positive while importing, battery positive while charging.
"""

from __future__ import annotations

from typing import Final

from .cloud.flows import energy_flows

# The cloud's flow keys, as the catalogue names them.
_KEYS: Final = {
    "batteryToGrid": "battery_to_grid",
    "batteryToHouse": "battery_to_house",
    "gridToBattery": "grid_to_battery",
    "gridToHouse": "grid_to_house",
    "solarToBattery": "solar_to_battery",
    "solarToGrid": "solar_to_grid",
    "solarToHouse": "solar_to_house",
}
FLOW_KEYS: Final[tuple[str, ...]] = tuple(_KEYS.values())


def modbus_flows(
    solar: float | None, grid: float | None, battery: float | None
) -> dict[str, float | None]:
    """Return the flows in W; all missing when any reading is missing."""
    if solar is None or grid is None or battery is None:
        return dict.fromkeys(FLOW_KEYS)
    return {
        _KEYS[key]: value
        for key, value in energy_flows(solar, grid, battery)
        if key in _KEYS
    }
