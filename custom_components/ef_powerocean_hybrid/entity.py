"""Base entity for EF PowerOcean Hybrid."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EcoflowCoordinator
from .ids import system_id
from .models import ControlEntityDef, EntityDef, shown_keys


class EcoFlowBaseEntity[DefinitionT: EntityDef](CoordinatorEntity[EcoflowCoordinator]):
    """An entity of the inverter's device, made from one definition."""

    _attr_has_entity_name = True
    # What the last write through _async_write_if_changed showed. None until then,
    # so the first update always writes over what was shown as the entity was added.
    _last_shown: tuple[object, ...] | None = None

    def __init__(
        self,
        coordinator: EcoflowCoordinator,
        entry: ConfigEntry,
        definition: DefinitionT,
    ) -> None:
        # The keys this entity shows, which the coordinator reads on demand.
        super().__init__(coordinator, context=shown_keys(definition))
        self._system_id = system_id(entry)
        self._definition = definition
        self._attr_unique_id = f"{self._system_id}_{definition.key}"
        self._attr_translation_key = definition.key

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device info."""
        identity = self.coordinator.identity
        # Device infos are dataclasses from Home Assistant 2026.11 on (dict-style
        # use is deprecated from 2026.12 and stops working in 2027.12), so the
        # firmware is passed in rather than set as a key afterwards. Left out
        # while unknown, so it does not clear a version the registry holds.
        identifiers = {(DOMAIN, self._system_id)}
        model = self.coordinator.inverter_model.traits.display_name
        if identity.firmware_version:
            return DeviceInfo(
                identifiers=identifiers,
                name="EcoFlow PowerOcean",
                manufacturer="EcoFlow",
                model=model,
                serial_number=identity.serial_number,
                sw_version=identity.firmware_version,
            )
        return DeviceInfo(
            identifiers=identifiers,
            name="EcoFlow PowerOcean",
            manufacturer="EcoFlow",
            model=model,
            serial_number=identity.serial_number,
        )

    @callback
    def _async_write_if_changed(self, *shown: object) -> None:
        """Write the state, unless nothing it shows changed since the last write.

        Whether the entity is available is part of what it shows: a value that
        holds steady must still be written as it becomes unavailable on a failed
        read, and as it becomes available again on the next good one (#219).
        """
        snapshot = (self.available, *shown)
        if snapshot == self._last_shown:
            return
        self._last_shown = snapshot
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        if not super().available or not self.coordinator.connected:
            return False
        # A reading the checks show to be wrong, such as a system level of 0 while
        # the batteries are full (#200) or one that stopped updating (#227), is not
        # shown as if it were real.
        distrusted = self.coordinator.control.reading_checks.distrusted
        if self._definition.key in distrusted:
            return False
        if getattr(self._definition, "derived_from", None) in distrusted:
            return False
        # Controls that only act while the device follows us carry a rule.
        if (
            isinstance(self._definition, ControlEntityDef)
            and self._definition.availability is not None
        ):
            return self._definition.availability(self.coordinator.control.status)
        return True
