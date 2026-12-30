"""Sensor platform for Speediance Gym Manager."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfMass, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, UNIT_LBS
from .coordinator import SpeedianceDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class SpeedianceSensorDescription(SensorEntityDescription):
    """Describes a Speediance sensor entity."""

    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    uses_weight_unit: bool = False


SENSORS: tuple[SpeedianceSensorDescription, ...] = (
    SpeedianceSensorDescription(
        key="last_workout",
        name="Last Workout",
        icon="mdi:dumbbell",
        value_fn=lambda d: (d.get("last_workout") or {}).get("title") or "None",
        attrs_fn=lambda d: d.get("last_workout") or {},
    ),
    SpeedianceSensorDescription(
        key="last_workout_volume",
        name="Last Workout Volume",
        icon="mdi:weight-kilogram",
        state_class=SensorStateClass.MEASUREMENT,
        uses_weight_unit=True,
        value_fn=lambda d: (d.get("last_workout") or {}).get("volume"),
    ),
    SpeedianceSensorDescription(
        key="streak_days",
        name="Workout Streak",
        icon="mdi:fire",
        native_unit_of_measurement="days",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.get("streak_days", 0),
    ),
    SpeedianceSensorDescription(
        key="weekly_volume",
        name="Weekly Volume",
        icon="mdi:weight-lifter",
        state_class=SensorStateClass.TOTAL,
        uses_weight_unit=True,
        value_fn=lambda d: d.get("weekly_volume", 0.0),
    ),
    SpeedianceSensorDescription(
        key="weekly_sessions",
        name="Weekly Sessions",
        icon="mdi:calendar-check",
        native_unit_of_measurement="sessions",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: d.get("weekly_sessions", 0),
    ),
    SpeedianceSensorDescription(
        key="weekly_calories",
        name="Weekly Calories",
        icon="mdi:flame",
        native_unit_of_measurement="kcal",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: d.get("weekly_calories", 0.0),
    ),
    SpeedianceSensorDescription(
        key="weekly_duration",
        name="Weekly Duration",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: d.get("weekly_duration_min", 0.0),
    ),
    SpeedianceSensorDescription(
        key="monthly_volume",
        name="Monthly Volume",
        icon="mdi:chart-bar",
        state_class=SensorStateClass.TOTAL,
        uses_weight_unit=True,
        value_fn=lambda d: d.get("monthly_volume", 0.0),
    ),
    SpeedianceSensorDescription(
        key="monthly_sessions",
        name="Monthly Sessions",
        icon="mdi:calendar-month",
        native_unit_of_measurement="sessions",
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: d.get("monthly_sessions", 0),
    ),
    SpeedianceSensorDescription(
        key="total_sessions_90d",
        name="Sessions (90 Days)",
        icon="mdi:counter",
        native_unit_of_measurement="sessions",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.get("total_sessions_90d", 0),
        attrs_fn=lambda d: {"total_volume_90d": d.get("total_volume_90d", 0.0)},
    ),
    SpeedianceSensorDescription(
        key="custom_workouts_count",
        name="Custom Workouts",
        icon="mdi:clipboard-list-outline",
        native_unit_of_measurement="workouts",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.get("custom_workouts_count", 0),
        attrs_fn=lambda d: {"workouts": (d.get("custom_workouts") or [])[:25]},
    ),
    SpeedianceSensorDescription(
        key="next_scheduled_workout",
        name="Next Scheduled Workout",
        icon="mdi:calendar-clock",
        value_fn=lambda d: (d.get("next_scheduled_workout") or {}).get("title") or "None",
        attrs_fn=lambda d: d.get("next_scheduled_workout") or {},
    ),
    SpeedianceSensorDescription(
        key="muscle_fatigue_peak",
        name="Peak Muscle Fatigue",
        icon="mdi:arm-flex",
        value_fn=lambda d: d.get("muscle_fatigue_peak_part") or "Recovered",
        attrs_fn=lambda d: {
            "peak_value": d.get("muscle_fatigue_peak_value"),
            "by_part": d.get("muscle_fatigue_by_part") or {},
        },
    ),
    SpeedianceSensorDescription(
        key="recovery_score",
        name="Recovery Score",
        icon="mdi:heart-pulse",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.get("recovery_score"),
    ),
    SpeedianceSensorDescription(
        key="sleep_score",
        name="Sleep Score",
        icon="mdi:sleep",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.get("sleep_score"),
    ),
    SpeedianceSensorDescription(
        key="body_weight",
        name="Body Weight",
        icon="mdi:scale-bathroom",
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        uses_weight_unit=True,
        value_fn=lambda d: d.get("body_weight"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Speediance sensors from a config entry."""
    coordinator: SpeedianceDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SpeedianceSensor(coordinator, entry, desc) for desc in SENSORS
    )


class SpeedianceSensor(CoordinatorEntity[SpeedianceDataUpdateCoordinator], SensorEntity):
    """Representation of a Speediance training metric sensor."""

    entity_description: SpeedianceSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SpeedianceDataUpdateCoordinator,
        entry: ConfigEntry,
        description: SpeedianceSensorDescription,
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
        if description.uses_weight_unit:
            self._attr_native_unit_of_measurement = (
                UnitOfMass.POUNDS if coordinator.unit == UNIT_LBS else UnitOfMass.KILOGRAMS
            )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data or {})
