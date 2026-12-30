"""Binary sensor platform for Speediance Gym Manager."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import SpeedianceDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class SpeedianceBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Speediance binary sensor."""

    is_on_fn: Callable[[dict[str, Any]], bool]


BINARY_SENSORS: tuple[SpeedianceBinarySensorDescription, ...] = (
    SpeedianceBinarySensorDescription(
        key="trained_today",
        name="Trained Today",
        icon="mdi:check-circle-outline",
        is_on_fn=lambda d: bool(d.get("trained_today")),
    ),
    SpeedianceBinarySensorDescription(
        key="workout_scheduled_today",
        name="Workout Scheduled Today",
        icon="mdi:calendar-today",
        is_on_fn=lambda d: bool(d.get("workout_scheduled_today")),
    ),
    SpeedianceBinarySensorDescription(
        key="api_connected",
        name="API Connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        is_on_fn=lambda d: bool(d.get("connected")),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Speediance binary sensors."""
    coordinator: SpeedianceDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SpeedianceBinarySensor(coordinator, entry, desc) for desc in BINARY_SENSORS
    )


class SpeedianceBinarySensor(
    CoordinatorEntity[SpeedianceDataUpdateCoordinator], BinarySensorEntity
):
    """Representation of a Speediance binary sensor."""

    entity_description: SpeedianceBinarySensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SpeedianceDataUpdateCoordinator,
        entry: ConfigEntry,
        description: SpeedianceBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Speediance {coordinator.device_label}",
            manufacturer=MANUFACTURER,
            model=coordinator.device_label,
        )

    @property
    def is_on(self) -> bool:
        return self.entity_description.is_on_fn(self.coordinator.data or {})
