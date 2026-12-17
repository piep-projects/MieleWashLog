"""Energy and water totals of all logged wash cycles, for the energy dashboard (FDS §7.1)."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EntryRuntime
from .const import DOMAIN

# TOTAL, not TOTAL_INCREASING: a drop must never count as a meter reset,
# that would add the whole total again (FDS WP-71).
SENSORS: dict[str, SensorEntityDescription] = {
    "energy": SensorEntityDescription(
        key="energy_total",
        translation_key="energy_total",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
    ),
    "water": SensorEntityDescription(
        key="water_total",
        translation_key="water_total",
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    rt: EntryRuntime = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(TotalSensor(hass, rt, kind, desc) for kind, desc in SENSORS.items())


class TotalSensor(SensorEntity):
    """Sum over all records; grows while a cycle is running."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, hass: HomeAssistant, rt: EntryRuntime, kind: str, desc: SensorEntityDescription
    ) -> None:
        self.entity_description = desc
        self._rt = rt
        self._kind = kind
        self._attr_unique_id = f"{rt.entry.entry_id}-{desc.key}"
        # Show up on the existing Miele device without claiming it.
        self.device_entry = dr.async_get(hass).async_get(rt.device_id)

    async def async_added_to_hass(self) -> None:
        self._rt.total_listeners.append(self.async_write_ha_state)

    async def async_will_remove_from_hass(self) -> None:
        self._rt.total_listeners.remove(self.async_write_ha_state)

    @property
    def native_value(self) -> float | None:
        return self._rt.totals.get(self._kind)
