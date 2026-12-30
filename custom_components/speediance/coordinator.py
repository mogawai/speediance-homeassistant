"""DataUpdateCoordinator and metric calculations for Speediance Gym Manager."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import Any

from .api import SpeedianceAddonClient, SpeedianceApiClient, SpeedianceAuthError, SpeedianceError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def _parse_record_date(record: dict[str, Any]) -> date | None:
    """Extract a YYYY-MM-DD local date from a Speediance training record."""
    for key in ("date", "trainingDate", "dayStr", "createTime", "startTime", "endTime"):
        val = record.get(key)
        if not val:
            continue
        if isinstance(val, (int, float)):
            # Epoch milliseconds or seconds
            ts = val / 1000.0 if val > 1e11 else float(val)
            try:
                return datetime.fromtimestamp(ts).date()
            except (OSError, OverflowError, ValueError):
                continue
        if isinstance(val, str):
            text = val.strip()
            if len(text) >= 10 and text[4] == "-" and text[7] == "-":
                try:
                    return date.fromisoformat(text[:10])
                except ValueError:
                    continue
    return None


def _record_volume(record: dict[str, Any]) -> float:
    for key in ("totalCapacity", "capacity", "volume", "totalVolume"):
        val = record.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                pass
    return 0.0


def _record_calories(record: dict[str, Any]) -> float:
    for key in ("calorie", "calories", "totalCalorie", "kcal"):
        val = record.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                pass
    return 0.0


def _record_duration_sec(record: dict[str, Any]) -> int:
    for key in ("duration", "trainingTime", "totalTime", "time"):
        val = record.get(key)
        if val is not None:
            try:
                return int(float(val))
            except (TypeError, ValueError):
                pass
    return 0


def _record_title(record: dict[str, Any]) -> str:
    for key in ("title", "name", "templateName", "courseName", "actionName"):
        val = record.get(key)
        if val:
            return str(val)
    return "Speediance Session"


def _infer_training_type(record: dict[str, Any]) -> str:
    raw_type = record.get("trainingType") or record.get("type")
    if str(raw_type) in {"10", "manual"}:
        return "manual"
    if str(raw_type) in {"1", "course"} or record.get("courseId"):
        return "course"
    if str(raw_type) in {"3", "free"}:
        return "free"
    if str(raw_type) in {"4", "ai"}:
        return "ai"
    return "custom"


def extract_calendar_items(raw_months: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten Speediance monthNew calendar responses into normalized scheduled/completed items."""
    items: list[dict[str, Any]] = []
    for day_entry in raw_months:
        if not isinstance(day_entry, dict):
            continue
        day_str = str(day_entry.get("date") or day_entry.get("day") or day_entry.get("thatDay") or "")[:10]
        if not day_str:
            continue

        # Scheduled custom templates / reservations
        for key in ("templateReservationList", "reservationList", "planList", "trainingPlanList", "customTemplateList"):
            entries = day_entry.get(key)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                code = str(entry.get("templateCode") or entry.get("code") or entry.get("id") or "")
                title = str(
                    entry.get("templateName")
                    or entry.get("name")
                    or entry.get("title")
                    or entry.get("courseName")
                    or "Scheduled Workout"
                )
                is_completed = bool(entry.get("isFinish") or entry.get("status") == 2)
                items.append(
                    {
                        "date": day_str,
                        "title": title,
                        "template_code": code,
                        "kind": "completed" if is_completed else "scheduled",
                        "source": key,
                    }
                )

        # Completed sessions sometimes nested under trainingList / recordList
        for key in ("trainingList", "recordList"):
            entries = day_entry.get(key)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                items.append(
                    {
                        "date": day_str,
                        "title": _record_title(entry),
                        "template_code": str(entry.get("templateCode") or ""),
                        "kind": "completed",
                        "source": key,
                    }
                )
    return items


def compute_training_summary(
    records: list[dict[str, Any]],
    workouts: list[dict[str, Any]],
    calendar_raw: list[dict[str, Any]],
    muscle_fatigue: list[dict[str, Any]],
    profile: dict[str, Any],
    recovery: dict[str, Any],
    sleep: dict[str, Any],
    health_score: dict[str, Any],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Compute Home Assistant sensor/calendar metrics from Speediance cloud payloads."""
    ref_today = today or date.today()
    week_start = ref_today - timedelta(days=ref_today.weekday())  # Monday
    month_start = ref_today.replace(day=1)

    parsed_sessions: list[tuple[date, dict[str, Any]]] = []
    trained_dates: set[date] = set()

    for rec in records:
        if not isinstance(rec, dict):
            continue
        rec_date = _parse_record_date(rec)
        if rec_date is None:
            continue
        trained_dates.add(rec_date)
        parsed_sessions.append((rec_date, rec))

    parsed_sessions.sort(key=lambda item: item[0], reverse=True)

    # Streak: consecutive days ending today or yesterday
    streak = 0
    cursor = ref_today if ref_today in trained_dates else ref_today - timedelta(days=1)
    while cursor in trained_dates:
        streak += 1
        cursor -= timedelta(days=1)

    weekly_volume = 0.0
    weekly_calories = 0.0
    weekly_duration_sec = 0
    weekly_sessions = 0
    monthly_volume = 0.0
    monthly_calories = 0.0
    monthly_sessions = 0
    total_volume_90d = 0.0

    completed_calendar_events: list[dict[str, Any]] = []
    for rec_date, rec in parsed_sessions:
        vol = _record_volume(rec)
        cal = _record_calories(rec)
        dur = _record_duration_sec(rec)
        total_volume_90d += vol

        if rec_date >= week_start:
            weekly_volume += vol
            weekly_calories += cal
            weekly_duration_sec += dur
            weekly_sessions += 1
        if rec_date >= month_start:
            monthly_volume += vol
            monthly_calories += cal
            monthly_sessions += 1

        completed_calendar_events.append(
            {
                "date": rec_date.isoformat(),
                "title": f"✓ {_record_title(rec)}",
                "kind": "completed",
                "template_code": str(rec.get("templateCode") or ""),
                "description": (
                    f"Completed session · Volume: {round(vol, 1)} · "
                    f"Calories: {round(cal)} kcal · Duration: {round(dur / 60)} min"
                ),
            }
        )

    last_workout: dict[str, Any] | None = None
    if parsed_sessions:
        last_date, last_rec = parsed_sessions[0]
        last_workout = {
            "id": last_rec.get("id") or last_rec.get("trainingId"),
            "title": _record_title(last_rec),
            "date": last_date.isoformat(),
            "volume": round(_record_volume(last_rec), 1),
            "calories": round(_record_calories(last_rec), 1),
            "duration_min": round(_record_duration_sec(last_rec) / 60.0, 1),
            "training_type": _infer_training_type(last_rec),
        }

    calendar_items = extract_calendar_items(calendar_raw)
    scheduled_items = [item for item in calendar_items if item["kind"] == "scheduled"]
    scheduled_items.sort(key=lambda item: item["date"])

    today_str = ref_today.isoformat()
    scheduled_today = [item for item in scheduled_items if item["date"] == today_str]
    upcoming = [item for item in scheduled_items if item["date"] >= today_str]
    next_scheduled = upcoming[0] if upcoming else None

    # Merge calendar events for HA CalendarEntity (scheduled + completed)
    calendar_events: list[dict[str, Any]] = []
    for item in scheduled_items:
        calendar_events.append(
            {
                "date": item["date"],
                "title": f"🏋️ {item['title']}",
                "kind": "scheduled",
                "template_code": item.get("template_code", ""),
                "description": f"Scheduled Speediance workout (code: {item.get('template_code') or 'n/a'})",
            }
        )
    calendar_events.extend(completed_calendar_events)

    # Peak muscle fatigue
    peak_fatigue_part: str | None = None
    peak_fatigue_value: float | None = None
    fatigue_map: dict[str, float] = {}
    for entry in muscle_fatigue:
        if not isinstance(entry, dict):
            continue
        part = str(
            entry.get("trainingPartName")
            or entry.get("partName")
            or entry.get("name")
            or entry.get("muscleName")
            or ""
        ).strip()
        raw_val = (
            entry.get("fatigueValue")
            if entry.get("fatigueValue") is not None
            else entry.get("fatigue", entry.get("load"))
        )
        if not part or raw_val is None:
            continue
        try:
            fval = float(raw_val)
        except (TypeError, ValueError):
            continue
        fatigue_map[part] = fval
        if peak_fatigue_value is None or fval > peak_fatigue_value:
            peak_fatigue_value = fval
            peak_fatigue_part = part

    # Health / Recovery / Profile extracts
    recovery_score = recovery.get("recoveryScore") or recovery.get("score")
    sleep_score = sleep.get("sleepScore") or sleep.get("score")
    body_weight = profile.get("weight") or profile.get("bodyWeight")

    return {
        "connected": True,
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "streak_days": streak,
        "trained_today": ref_today in trained_dates,
        "scheduled_today": scheduled_today,
        "workout_scheduled_today": bool(scheduled_today),
        "weekly_volume": round(weekly_volume, 1),
        "weekly_calories": round(weekly_calories, 1),
        "weekly_duration_min": round(weekly_duration_sec / 60.0, 1),
        "weekly_sessions": weekly_sessions,
        "monthly_volume": round(monthly_volume, 1),
        "monthly_calories": round(monthly_calories, 1),
        "monthly_sessions": monthly_sessions,
        "total_sessions_90d": len(parsed_sessions),
        "total_volume_90d": round(total_volume_90d, 1),
        "custom_workouts_count": len(workouts),
        "custom_workouts": [
            {
                "id": w.get("id"),
                "code": w.get("code"),
                "name": w.get("name"),
                "action_count": w.get("actionNum") or len(w.get("actionLibraryList") or []),
                "total_capacity": w.get("totalCapacity"),
            }
            for w in workouts
            if isinstance(w, dict)
        ],
        "last_workout": last_workout,
        "next_scheduled_workout": next_scheduled,
        "calendar_events": calendar_events,
        "muscle_fatigue_peak_part": peak_fatigue_part,
        "muscle_fatigue_peak_value": peak_fatigue_value,
        "muscle_fatigue_by_part": fatigue_map,
        "recovery_score": recovery_score,
        "sleep_score": sleep_score,
        "health_score": health_score.get("healthScore") or health_score.get("score"),
        "body_weight": body_weight,
        "profile": {
            "nickname": profile.get("nickName") or profile.get("nickname"),
            "unit": profile.get("unit"),
            "height": profile.get("height"),
            "weight": body_weight,
        },
    }


try:
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import ConfigEntryAuthFailed
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
except ImportError:  # Allows importing & unit-testing pure logic outside HA runtime
    from typing import Generic, TypeVar

    _T = TypeVar("_T")
    HomeAssistant = Any  # type: ignore[misc,assignment]
    ConfigEntryAuthFailed = SpeedianceAuthError  # type: ignore[misc,assignment]
    UpdateFailed = SpeedianceError  # type: ignore[misc,assignment]

    class DataUpdateCoordinator(Generic[_T]):  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.data: dict[str, Any] = {}


class SpeedianceDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator polling Speediance Cloud or the local Speediance Manager Add-on."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: SpeedianceApiClient | SpeedianceAddonClient,
        *,
        scan_interval_minutes: int = 15,
        unit: str = "kg",
        device_label: str = "Gym Monster 3",
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=max(5, int(scan_interval_minutes))),
        )
        self.client = client
        self.unit = unit
        self.device_label = device_label

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            if isinstance(self.client, SpeedianceAddonClient):
                return await self.client.get_snapshot()

            today = date.today()
            start_90d = (today - timedelta(days=90)).isoformat()
            end_str = today.isoformat()
            this_month = today.strftime("%Y-%m")
            next_month_date = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
            next_month = next_month_date.strftime("%Y-%m")

            records = await self.client.get_training_records(start_90d, end_str)
            workouts = await self.client.get_user_workouts()
            cal_this = await self.client.get_calendar_month(this_month)
            cal_next = await self.client.get_calendar_month(next_month)
            fatigue = await self.client.get_muscle_fatigue()
            profile = await self.client.get_profile()
            recovery = await self.client.get_recovery(end_str)
            sleep = await self.client.get_sleep(end_str)
            health_score = await self.client.get_health_score()

            return compute_training_summary(
                records=records,
                workouts=workouts,
                calendar_raw=[*cal_this, *cal_next],
                muscle_fatigue=fatigue,
                profile=profile,
                recovery=recovery,
                sleep=sleep,
                health_score=health_score,
                today=today,
            )
        except SpeedianceAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SpeedianceError as err:
            raise UpdateFailed(str(err)) from err
