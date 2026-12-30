"""Calendar platform for Speediance Gym Manager."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityFeature,
    CalendarEvent,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import SpeedianceError
from .const import DOMAIN, MANUFACTURER
from .coordinator import SpeedianceDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Speediance workout calendar entity."""
    coordinator: SpeedianceDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SpeedianceCalendar(coordinator, entry)])


class SpeedianceCalendar(CoordinatorEntity[SpeedianceDataUpdateCoordinator], CalendarEntity):
    """Calendar showing Speediance scheduled and completed workouts."""

    _attr_has_entity_name = True
    _attr_name = "Workouts"
    _attr_icon = "mdi:calendar-dumbbell"
    _attr_supported_features = (
        CalendarEntityFeature.CREATE_EVENT | CalendarEntityFeature.DELETE_EVENT
    )

    def __init__(
        self,
        coordinator: SpeedianceDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_workouts_calendar"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Speediance {coordinator.device_label}",
            manufacturer=MANUFACTURER,
            model=coordinator.device_label,
        )

    def _to_calendar_event(self, raw: dict[str, Any]) -> CalendarEvent | None:
        day_str = raw.get("date")
        if not day_str:
            return None
        try:
            start_day = date.fromisoformat(day_str[:10])
        except ValueError:
            return None
        code = raw.get("template_code") or ""
        kind = raw.get("kind") or "scheduled"
        uid = f"{kind}:{day_str}:{code}:{raw.get('title', '')}"
        return CalendarEvent(
            start=start_day,
            end=start_day + timedelta(days=1),
            summary=raw.get("title") or "Speediance Workout",
            description=raw.get("description") or "",
            uid=uid,
        )

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next upcoming or today's Speediance event."""
        today = date.today()
        events = [
            ev
            for raw in (self.coordinator.data or {}).get("calendar_events", [])
            if (ev := self._to_calendar_event(raw)) is not None and ev.end > today
        ]
        if not events:
            return None
        events.sort(key=lambda e: e.start)
        return events[0]

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return calendar events within the requested date window."""
        start_d = start_date.date()
        end_d = end_date.date()
        result: list[CalendarEvent] = []
        for raw in (self.coordinator.data or {}).get("calendar_events", []):
            ev = self._to_calendar_event(raw)
            if ev is None:
                continue
            if ev.end > start_d and ev.start <= end_d:
                result.append(ev)
        result.sort(key=lambda e: e.start)
        return result

    async def async_create_event(self, **kwargs: Any) -> None:
        """Schedule a custom Speediance workout by name or template code from HA Calendar."""
        summary = str(kwargs.get("summary") or "").strip()
        dtstart = kwargs.get("dtstart")
        if isinstance(dtstart, datetime):
            target_day = dtstart.date().isoformat()
        elif isinstance(dtstart, date):
            target_day = dtstart.isoformat()
        else:
            raise HomeAssistantError("Event start date is required to schedule a workout")

        workouts = (self.coordinator.data or {}).get("custom_workouts") or []
        matched_code = ""
        for w in workouts:
            if not isinstance(w, dict):
                continue
            code = str(w.get("code") or "")
            name = str(w.get("name") or "")
            if summary.lower() in {code.lower(), name.lower()}:
                matched_code = code
                break

        if not matched_code:
            # Allow passing template code directly in description as `code:<VALUE>`
            desc = str(kwargs.get("description") or "")
            if desc.startswith("code:"):
                matched_code = desc.split("code:", 1)[1].strip()
            else:
                raise HomeAssistantError(
                    f"No Speediance custom workout matched '{summary}'. "
                    "Use an existing workout name or template code."
                )

        try:
            await self.coordinator.client.schedule_workout(
                target_day, matched_code, schedule=True
            )
            await self.coordinator.async_request_refresh()
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_delete_event(
        self,
        uid: str,
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        """Unschedule a scheduled workout from the Speediance calendar."""
        parts = uid.split(":", 3)
        if len(parts) < 3 or parts[0] != "scheduled":
            raise HomeAssistantError("Only scheduled future workouts can be unscheduled")
        day_str, template_code = parts[1], parts[2]
        if not template_code:
            raise HomeAssistantError("Cannot unschedule event without a template code")
        try:
            await self.coordinator.client.schedule_workout(
                day_str, template_code, schedule=False
            )
            await self.coordinator.async_request_refresh()
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err
