"""Tests for device and system ID helpers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from custom_components.ef_powerocean_hybrid.ids import device_entry_ids


def test_device_entry_ids_uses_config_entry_id() -> None:
    device = SimpleNamespace(config_entry_id="entry-1")

    assert device_entry_ids(cast(Any, device)) == {"entry-1"}


def test_device_entry_ids_returns_empty_set_when_config_entry_id_is_none() -> None:
    device = SimpleNamespace(config_entry_id=None)

    assert device_entry_ids(cast(Any, device)) == set()


def test_device_entry_ids_falls_back_to_config_entries_on_older_ha() -> None:
    """Home Assistant versions before 2026.10 expose config_entries, not config_entry_id."""
    device = SimpleNamespace(config_entries={"entry-1", "entry-2"})

    assert device_entry_ids(cast(Any, device)) == {"entry-1", "entry-2"}
