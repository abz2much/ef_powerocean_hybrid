"""Grid Power Import and Export with the cloud: split from the joined Grid Power.

They take the value Grid Power shows, from the same source, so they follow its
handover from Modbus to the cloud and go unavailable with it.
"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from typing import Any, cast

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ef_powerocean_hybrid import const
from custom_components.ef_powerocean_hybrid.joined_sensor import (
    GridPowerPart,
    JoinedSensor,
)
from custom_components.ef_powerocean_hybrid.sources import Reading
from tests.cloud.conftest import SetUp
from tests.cloud.fakes import CLOUD_SN, SERIAL, FakeApi, model86_response
from tests.fake_inverter import FakeInverter

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SPLIT = ("grid_power_import", "grid_power_export")


def _sensor(key: str, modbus: Any, cloud: Any) -> JoinedSensor:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=SERIAL,
        data={const.CONF_CLOUD_SERIAL: CLOUD_SN},
    )
    return GridPowerPart(entry, key, cast(Any, modbus), cast(Any, cloud))


def _modbus(grid_power: float, distrusted: frozenset[str] = frozenset()) -> Any:
    return SimpleNamespace(
        last_update_success=True,
        connected=True,
        data={"grid_power": grid_power},
        control=SimpleNamespace(reading_checks=SimpleNamespace(distrusted=distrusted)),
        last_good_poll=dt_util.utcnow(),
        scan_interval=5,
    )


def _cloud(grid_power: float) -> Any:
    return SimpleNamespace(
        data={},
        report_seen={},
        last_success_at=None,
        live={"grid_power": Reading(grid_power, dt_util.utcnow())},
    )


@pytest.mark.parametrize(
    ("grid_power", "imported", "exported"),
    (
        (1234.6, 1235, 0),
        (-567.6, 0, 568),
        (-0.4, 0, 0),
    ),
)
def test_the_split_follows_modbus_grid_power(
    grid_power: float, imported: int, exported: int
) -> None:
    shown = {}
    for key in SPLIT:
        sensor = _sensor(key, _modbus(grid_power), _cloud(9999.0))
        sensor.update_from_sources()
        assert sensor.extra_state_attributes == {"source": "modbus"}
        shown[key] = sensor.native_value

    assert shown == {"grid_power_import": imported, "grid_power_export": exported}
    assert str(shown["grid_power_export"]) == str(exported)


def test_the_split_follows_the_cloud_when_modbus_is_gone() -> None:
    imported = _sensor("grid_power_import", None, _cloud(-812.2))
    exported = _sensor("grid_power_export", None, _cloud(-812.2))
    imported.update_from_sources()
    exported.update_from_sources()

    assert (imported.native_value, exported.native_value) == (0, 812)
    assert exported.extra_state_attributes == {"source": "mqtt"}


def test_a_distrusted_grid_power_hands_the_split_to_the_cloud() -> None:
    sensor = _sensor(
        "grid_power_import",
        _modbus(300.0, distrusted=frozenset({"grid_power"})),
        _cloud(450.0),
    )
    sensor.update_from_sources()

    assert sensor.native_value == 450
    assert sensor.extra_state_attributes == {"source": "mqtt"}


def test_the_split_is_unavailable_with_no_fresh_source() -> None:
    sensor = _sensor("grid_power_export", None, None)
    sensor.update_from_sources()

    assert sensor.available is False


@pytest.mark.parametrize("key", SPLIT)
def test_the_unique_id_is_the_modbus_sensors(key: str) -> None:
    """The entity ID stays the same when the cloud is added or removed."""
    assert _sensor(key, None, None).unique_id == f"{SERIAL}_{key}"


async def test_a_hybrid_entry_joins_the_split(
    hass: HomeAssistant, hybrid_entry: MockConfigEntry, set_up_hybrid: SetUp
) -> None:
    await set_up_hybrid(hybrid_entry, FakeApi(fetch=[model86_response()]))

    component = hass.data["entity_components"]["sensor"]
    registry = er.async_get(hass)
    for key in SPLIT:
        entity_id = registry.async_get_entity_id(
            "sensor", const.DOMAIN, f"{SERIAL}_{key}"
        )
        assert entity_id is not None, key
        assert isinstance(component.get_entity(entity_id), JoinedSensor), key


async def test_a_modbus_only_entry_has_the_split_from_modbus(
    hass: HomeAssistant, hybrid_entry: MockConfigEntry, inverter: FakeInverter
) -> None:
    # Exporting 1234.6 W, sent low word first as the device does.
    low, high = struct.unpack("<HH", struct.pack("<f", -1234.6))
    address = const.REGISTERS_BY_KEY["grid_power"].address
    inverter.registers[address], inverter.registers[address + 1] = low, high
    data = {
        k: v
        for k, v in hybrid_entry.data.items()
        if k in (const.CONF_HOST, const.CONF_PORT)
    }
    hass.config_entries.async_update_entry(hybrid_entry, data=data)
    assert await hass.config_entries.async_setup(hybrid_entry.entry_id)
    await hass.async_block_till_done()

    component = hass.data["entity_components"]["sensor"]
    registry = er.async_get(hass)

    def shown(key: str) -> tuple[Any, float]:
        entity_id = registry.async_get_entity_id(
            "sensor", const.DOMAIN, f"{SERIAL}_{key}"
        )
        assert entity_id is not None, key
        state = hass.states.get(entity_id)
        assert state is not None, key
        return component.get_entity(entity_id), float(state.state)

    imported, exported = shown("grid_power_import"), shown("grid_power_export")
    for entity, _ in (imported, exported):
        assert not isinstance(entity, JoinedSensor)
    assert (imported[1], exported[1]) == (0, 1235)
    assert imported[1] - exported[1] == shown("grid_power")[1]
