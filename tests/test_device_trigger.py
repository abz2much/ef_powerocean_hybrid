"""The integration's events, offered as device triggers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from homeassistant.components import automation
from homeassistant.components.device_automation import (
    DeviceAutomationType,
    async_get_device_automations,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.ef_powerocean_hybrid import const, device_trigger
from custom_components.ef_powerocean_hybrid.runtime import HybridData

INTEGRATION = Path(const.__file__).parent


def _inverter_device(
    hass: HomeAssistant, serial: str, *, with_modbus: bool = True
) -> tuple[MockConfigEntry, str]:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=serial,
        state=ConfigEntryState.LOADED,
    )
    entry.add_to_hass(hass)
    entry.runtime_data = HybridData(
        modbus=cast(Any, object()) if with_modbus else None,
        cloud=None if with_modbus else cast(Any, object()),
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, serial)}
    )
    return entry, device.id


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_inverter_offers_a_trigger_for_each_event(
    hass: HomeAssistant,
) -> None:
    _, device_id = _inverter_device(hass, "HJ31")

    triggers = (
        await async_get_device_automations(
            hass, DeviceAutomationType.TRIGGER, [device_id]
        )
    )[device_id]

    assert {
        trigger["type"] for trigger in triggers if trigger["domain"] == const.DOMAIN
    } == {event.removeprefix(f"{const.DOMAIN}_") for event in const.EVENTS}


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_battery_pack_and_cloud_only_devices_offer_no_triggers(
    hass: HomeAssistant,
) -> None:
    entry, _ = _inverter_device(hass, "HJ31", with_modbus=True)
    battery_pack = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(const.DOMAIN, "HJ31_bp1")},
    )
    _, cloud_only_id = _inverter_device(hass, "HJ32", with_modbus=False)

    automations = await async_get_device_automations(
        hass, DeviceAutomationType.TRIGGER, [battery_pack.id, cloud_only_id]
    )

    assert [
        t for t in automations[battery_pack.id] if t["domain"] == const.DOMAIN
    ] == []
    assert [
        t for t in automations[cloud_only_id] if t["domain"] == const.DOMAIN
    ] == []


def test_every_trigger_has_an_english_name() -> None:
    translations = json.loads((INTEGRATION / "translations" / "en.json").read_text())

    assert set(translations["device_automation"]["trigger_type"]) == set(
        device_trigger.TRIGGER_EVENTS
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_trigger_fires_for_its_own_inverter_only(
    hass: HomeAssistant,
) -> None:
    _, device_id = _inverter_device(hass, "HJ31")
    _, other_id = _inverter_device(hass, "HJ32")
    fired = async_capture_events(hass, "test_triggered")
    assert await async_setup_component(
        hass,
        automation.DOMAIN,
        {
            automation.DOMAIN: {
                "triggers": {
                    "trigger": "device",
                    "domain": const.DOMAIN,
                    "device_id": device_id,
                    "type": "firmware_changed",
                },
                "actions": {
                    "event": "test_triggered",
                    "event_data": {"to": "{{ trigger.event.data.to }}"},
                },
            }
        },
    )

    hass.bus.async_fire(
        const.EVENT_FIRMWARE_CHANGED, {"device_id": other_id, "to": "6.50.99.170"}
    )
    hass.bus.async_fire(const.EVENT_COMMAND_EXPIRED, {"device_id": device_id})
    hass.bus.async_fire(
        const.EVENT_FIRMWARE_CHANGED, {"device_id": device_id, "to": "6.50.99.171"}
    )
    await hass.async_block_till_done()

    assert [event.data["to"] for event in fired] == ["6.50.99.171"]
