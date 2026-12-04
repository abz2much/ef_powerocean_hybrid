"""The inverter's device info, made in one go.

Home Assistant 2027.12 turns device infos into dataclasses, so a key set on one
afterwards stops working. The firmware is passed in as the info is made.
"""

from __future__ import annotations

from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.ef_powerocean_hybrid import entity


def _read_only_info(**fields: Any) -> MappingProxyType[str, Any]:
    """A device info that, like a dataclass, takes no keys after it is made."""
    return MappingProxyType(fields)


def _device_info(firmware: str | None) -> Any:
    coordinator = SimpleNamespace(
        identity=SimpleNamespace(
            serial_number="TEST-SERIAL", firmware_version=firmware
        ),
        inverter_model=SimpleNamespace(traits=SimpleNamespace(display_name="Model")),
    )
    owner = SimpleNamespace(coordinator=coordinator, _system_id="system")
    with patch.object(entity, "DeviceInfo", _read_only_info):
        return vars(entity.EcoFlowBaseEntity)["device_info"].fget(owner)


def test_the_firmware_is_passed_in_as_the_info_is_made() -> None:
    assert _device_info("1.2.3.4")["sw_version"] == "1.2.3.4"


@pytest.mark.parametrize("firmware", (None, ""))
def test_an_unknown_firmware_is_left_out(firmware: str | None) -> None:
    # Left out, so it does not clear a version the registry already holds.
    assert "sw_version" not in _device_info(firmware)
