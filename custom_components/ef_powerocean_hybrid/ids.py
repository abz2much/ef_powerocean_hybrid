"""The key of a system's entities and devices."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import device_registry as dr


def system_id(entry: ConfigEntry) -> str:
    """Return the key of the system's entities and device: its serial.

    An entry whose serial could not be read yet keeps its host:port unique ID;
    its entry ID stands in until the serial is known.
    """
    unique_id = entry.unique_id
    return unique_id if unique_id and ":" not in unique_id else entry.entry_id


def device_entry_ids(device: dr.DeviceEntry | dr.ChildDeviceEntry) -> set[str]:
    """Return the config entries of a device.

    Home Assistant 2026.10 gives a device a single config_entry_id and deprecates
    config_entries, which older versions still need.
    """
    if hasattr(device, "config_entry_id"):
        return {device.config_entry_id} if device.config_entry_id else set()
    return set(device.config_entries)
