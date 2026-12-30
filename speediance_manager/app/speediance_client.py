"""Self-contained Speediance Cloud API client and training analytics for the HA Add-on."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import logging
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

_LOGGER = logging.getLogger(__name__)

REGION_HOSTS: dict[str, str] = {
    "Global": "api2.speediance.com",
    "EU": "euapi.speediance.com",
}

LOGIN_CLIENT_TYPES: dict[str, tuple[str, str]] = {
    "nano": ("NANO", "1"),
    "bike": ("BIKE", "1"),
    "phone": ("SOFTWARE", "41000"),
    "gym-monster": ("HARDWARE", "1"),
}

RELOGIN_ON_DISPLACEMENT: frozenset[str] = frozenset({"nano", "bike"})
DEFAULT_VERSION_CODE = "41000"
DEFAULT_MOBILE_DEVICES = (
    '{"brand":"google","device":"emulator64_x86_64_arm64",'
    '"deviceType":"sdk_gphone64_x86_64","os":"","os_version":"31","manufacturer":"Google"}'
)
VITA_LEVEL_MIN = 1


class SpeedianceError(Exception):
    """Base exception for Speediance API errors."""


class SpeedianceAuthError(SpeedianceError):
    """Raised when credentials are missing, invalid, or expired."""


class SpeedianceProtocolError(SpeedianceError):
    """Raised when the request shape is rejected by Speediance."""


def format_timezone_headers(tz_name: str | None = None) -> dict[str, str]:
    tzinfo = None
    resolved = tz_name or ""
    if resolved:
        try:
            tzinfo = ZoneInfo(resolved)
        except ZoneInfoNotFoundError:
            tzinfo = None
    now = datetime.now(tzinfo) if tzinfo else datetime.now().astimezone()
    offset = now.utcoffset()
    total_seconds = int(offset.total_seconds()) if offset is not None else 0
    sign = "+" if total_seconds >= 0 else "-"
    abs_sec = abs(total_seconds)
    hh = abs_sec // 3600
    mm = (abs_sec % 3600) // 60
    return {
        "Timezone": resolved if tzinfo is not None else f"GMT{sign}{hh:02d}:{mm:02d}",
        "Utc_offset": f"{sign}{hh:02d}{mm:02d}",
    }


def _safe_float_list(value: Any) -> list[float]:
    if not isinstance(value, list):
        return []
    out: list[float] = []
    for item in value:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            continue
    return out


def normalize_session_detail(raw_detail: Any) -> list[dict[str, Any]]:
    """Normalize completed session detail honoring completionMethod, dual-cable weights, and ragged channels."""
    if isinstance(raw_detail, dict):
        items = raw_detail.get("actionList") or raw_detail.get("trainingInfoDetailList") or []
        if not isinstance(items, list):
            return []
    elif isinstance(raw_detail, list):
        items = raw_detail
    else:
        return []

    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        completion_method = int(item.get("completionMethod") or 1)
        data_stat_type = int(item.get("dataStatType") or 0)
        finished_reps = item.get("finishedReps") or []
        sets_out: list[dict[str, Any]] = []
        max_weight = 0.0
        total_volume = 0.0

        for idx, rep_set in enumerate(finished_reps):
            if not isinstance(rep_set, dict):
                continue
            target_count = int(rep_set.get("targetCount") or 0)
            finished_count = int(rep_set.get("finishedCount") or 0)
            elapsed_sec = int(rep_set.get("time") or 0)
            skipped = elapsed_sec == 0 and finished_count == 0
            detail = rep_set.get("trainingInfoDetail") or {}

            left_w = _safe_float_list(detail.get("leftWeights"))
            right_w = _safe_float_list(detail.get("rightWeights"))
            fallback_w = _safe_float_list(detail.get("weights"))
            left_watts = _safe_float_list(detail.get("leftWatts"))
            right_watts = _safe_float_list(detail.get("rightWatts"))
            left_speed = _safe_float_list(detail.get("leftRopeSpeeds"))
            right_speed = _safe_float_list(detail.get("rightRopeSpeeds"))
            left_rom = _safe_float_list(detail.get("leftAmplitudes"))
            right_rom = _safe_float_list(detail.get("rightAmplitudes"))

            if left_w and right_w:
                eff_w = round((sum(left_w) / len(left_w)) + (sum(right_w) / len(right_w)), 2)
                peak_w = round(max(left_w) + max(right_w), 2)
            elif left_w:
                eff_w = round(sum(left_w) / len(left_w), 2)
                peak_w = round(max(left_w), 2)
            elif right_w:
                eff_w = round(sum(right_w) / len(right_w), 2)
                peak_w = round(max(right_w), 2)
            elif fallback_w:
                eff_w = round(sum(fallback_w) / len(fallback_w), 2)
                peak_w = round(max(fallback_w), 2)
            else:
                eff_w = float(rep_set.get("weight") or 0)
                peak_w = eff_w

            watts_all = left_watts + right_watts
            speed_all = left_speed + right_speed
            rom_all = left_rom + right_rom
            set_vol = 0.0
            if not skipped and data_stat_type != 6:
                rep_basis = finished_count if completion_method in (1, 5) else 1
                set_vol = round(eff_w * rep_basis, 1)

            max_weight = max(max_weight, peak_w)
            total_volume += set_vol
            sets_out.append(
                {
                    "set_index": idx + 1,
                    "completion_method": completion_method,
                    "target": target_count,
                    "target_unit": "reps" if completion_method == 1 else "sec",
                    "finished_reps": finished_count,
                    "duration_sec": elapsed_sec,
                    "skipped": skipped,
                    "weight": eff_w,
                    "peak_weight": peak_w,
                    "level": rep_set.get("level"),
                    "avg_watts": round(sum(watts_all) / len(watts_all), 1) if watts_all else None,
                    "peak_watts": round(max(watts_all), 1) if watts_all else None,
                    "avg_speed_ms": round(sum(speed_all) / len(speed_all), 2) if speed_all else None,
                    "avg_rom_m": round(sum(rom_all) / len(rom_all), 2) if rom_all else None,
                    "left_right": rep_set.get("leftRight"),
                    "channels": {
                        "left_weights": left_w,
                        "right_weights": right_w,
                        "left_watts": left_watts,
                        "right_watts": right_watts,
                        "left_speed": left_speed,
                        "right_speed": right_speed,
                        "left_rom": left_rom,
                        "right_rom": right_rom,
                    },
                }
            )

        normalized.append(
            {
                "group_id": item.get("groupId") or item.get("actionLibraryGroupId"),
                "name": item.get("actionName") or item.get("name") or "Exercise",
                "completion_method": completion_method,
                "data_stat_type": data_stat_type,
                "max_weight": round(max_weight, 1),
                "total_volume": round(total_volume, 1),
                "force_control_score": item.get("forceControlScore"),
                "amplitude_stable_score": item.get("amplitudeStableScore"),
                "bilateral_balance_score": item.get("bilateralBalanceScore"),
                "completion_score": item.get("completionScore"),
                "pr_flags": {
                    "max_weight": bool(item.get("maxWeightPr")),
                    "one_rep_max": bool(item.get("oneRepMaxPr")),
                    "total_capacity": bool(item.get("totalCapacityPr")),
                },
                "sets": sets_out,
            }
        )
    return normalized


def parse_record_date(record: dict[str, Any]) -> date | None:
    for key in ("date", "trainingDate", "dayStr", "createTime", "startTime", "endTime"):
        val = record.get(key)
        if not val:
            continue
        if isinstance(val, (int, float)):
            ts = val / 1000.0 if val > 1e11 else float(val)
            try:
                return datetime.fromtimestamp(ts).date()
            except (OSError, OverflowError, ValueError):
                continue
        if isinstance(val, str) and len(val.strip()) >= 10 and val.strip()[4] == "-":
            try:
                return date.fromisoformat(val.strip()[:10])
            except ValueError:
                continue
    return None


def compute_snapshot(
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
    """Compute unified dashboard & Home Assistant snapshot metrics."""
    ref_today = today or date.today()
    week_start = ref_today - timedelta(days=ref_today.weekday())
    month_start = ref_today.replace(day=1)

    parsed: list[tuple[date, dict[str, Any]]] = []
    trained_dates: set[date] = set()
    daily_volume: dict[str, float] = {}
    daily_calories: dict[str, float] = {}

    for rec in records:
        if not isinstance(rec, dict):
            continue
        rdate = parse_record_date(rec)
        if rdate is None:
            continue
        trained_dates.add(rdate)
        parsed.append((rdate, rec))
        dstr = rdate.isoformat()
        vol = float(rec.get("totalCapacity") or rec.get("capacity") or rec.get("volume") or 0)
        cal = float(rec.get("calorie") or rec.get("calories") or rec.get("totalCalorie") or 0)
        daily_volume[dstr] = round(daily_volume.get(dstr, 0.0) + vol, 1)
        daily_calories[dstr] = round(daily_calories.get(dstr, 0.0) + cal, 1)

    parsed.sort(key=lambda x: x[0], reverse=True)

    streak = 0
    cursor = ref_today if ref_today in trained_dates else ref_today - timedelta(days=1)
    while cursor in trained_dates:
        streak += 1
        cursor -= timedelta(days=1)

    weekly_vol = weekly_cal = monthly_vol = monthly_cal = total_vol_90d = 0.0
    weekly_dur = 0
    weekly_sessions = monthly_sessions = 0
    completed_events: list[dict[str, Any]] = []

    for rdate, rec in parsed:
        vol = float(rec.get("totalCapacity") or rec.get("capacity") or rec.get("volume") or 0)
        cal = float(rec.get("calorie") or rec.get("calories") or rec.get("totalCalorie") or 0)
        dur = int(float(rec.get("duration") or rec.get("trainingTime") or rec.get("totalTime") or 0))
        title = str(rec.get("title") or rec.get("name") or rec.get("templateName") or "Speediance Session")
        total_vol_90d += vol
        if rdate >= week_start:
            weekly_vol += vol
            weekly_cal += cal
            weekly_dur += dur
            weekly_sessions += 1
        if rdate >= month_start:
            monthly_vol += vol
            monthly_cal += cal
            monthly_sessions += 1
        completed_events.append(
            {
                "date": rdate.isoformat(),
                "title": f"✓ {title}",
                "kind": "completed",
                "template_code": str(rec.get("templateCode") or ""),
                "description": f"Completed · Volume {round(vol, 1)} · {round(cal)} kcal · {round(dur / 60)} min",
            }
        )

    last_workout = None
    if parsed:
        ldate, lrec = parsed[0]
        raw_t = str(lrec.get("trainingType") or lrec.get("type") or "")
        ttype = {"10": "manual", "1": "course", "3": "free", "4": "ai"}.get(raw_t, "custom")
        last_workout = {
            "id": lrec.get("id") or lrec.get("trainingId"),
            "title": str(lrec.get("title") or lrec.get("name") or lrec.get("templateName") or "Speediance Session"),
            "date": ldate.isoformat(),
            "volume": round(float(lrec.get("totalCapacity") or lrec.get("capacity") or 0), 1),
            "calories": round(float(lrec.get("calorie") or lrec.get("calories") or 0), 1),
            "duration_min": round(int(float(lrec.get("duration") or lrec.get("trainingTime") or 0)) / 60.0, 1),
            "training_type": ttype,
        }

    scheduled_items: list[dict[str, Any]] = []
    for day_entry in calendar_raw:
        if not isinstance(day_entry, dict):
            continue
        day_str = str(day_entry.get("date") or day_entry.get("day") or day_entry.get("thatDay") or "")[:10]
        if not day_str:
            continue
        for key in ("templateReservationList", "reservationList", "planList", "trainingPlanList", "customTemplateList"):
            for entry in day_entry.get(key) or []:
                if not isinstance(entry, dict) or entry.get("isFinish") or entry.get("status") == 2:
                    continue
                scheduled_items.append(
                    {
                        "date": day_str,
                        "title": str(entry.get("templateName") or entry.get("name") or entry.get("title") or "Scheduled Workout"),
                        "template_code": str(entry.get("templateCode") or entry.get("code") or ""),
                        "kind": "scheduled",
                    }
                )
    scheduled_items.sort(key=lambda x: x["date"])
    today_str = ref_today.isoformat()
    scheduled_today = [x for x in scheduled_items if x["date"] == today_str]
    upcoming = [x for x in scheduled_items if x["date"] >= today_str]

    calendar_events = [
        {
            "date": item["date"],
            "title": f"🏋️ {item['title']}",
            "kind": "scheduled",
            "template_code": item["template_code"],
            "description": f"Scheduled Speediance workout (code: {item['template_code'] or 'n/a'})",
        }
        for item in scheduled_items
    ] + completed_events

    fatigue_map: dict[str, float] = {}
    peak_part = None
    peak_val = None
    for entry in muscle_fatigue:
        if not isinstance(entry, dict):
            continue
        part = str(entry.get("trainingPartName") or entry.get("partName") or entry.get("name") or "").strip()
        raw_v = entry.get("fatigueValue") if entry.get("fatigueValue") is not None else entry.get("fatigue")
        if part and raw_v is not None:
            try:
                fval = float(raw_v)
            except (TypeError, ValueError):
                continue
            fatigue_map[part] = fval
            if peak_val is None or fval > peak_val:
                peak_val = fval
                peak_part = part

    return {
        "connected": True,
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "streak_days": streak,
        "trained_today": ref_today in trained_dates,
        "scheduled_today": scheduled_today,
        "workout_scheduled_today": bool(scheduled_today),
        "weekly_volume": round(weekly_vol, 1),
        "weekly_calories": round(weekly_cal, 1),
        "weekly_duration_min": round(weekly_dur / 60.0, 1),
        "weekly_sessions": weekly_sessions,
        "monthly_volume": round(monthly_vol, 1),
        "monthly_calories": round(monthly_cal, 1),
        "monthly_sessions": monthly_sessions,
        "total_sessions_90d": len(parsed),
        "total_volume_90d": round(total_vol_90d, 1),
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
        "next_scheduled_workout": upcoming[0] if upcoming else None,
        "calendar_events": calendar_events,
        "daily_volume": daily_volume,
        "daily_calories": daily_calories,
        "muscle_fatigue_peak_part": peak_part,
        "muscle_fatigue_peak_value": peak_val,
        "muscle_fatigue_by_part": fatigue_map,
        "recovery_score": recovery.get("recoveryScore") or recovery.get("score"),
        "sleep_score": sleep.get("sleepScore") or sleep.get("score"),
        "health_score": health_score.get("healthScore") or health_score.get("score"),
        "body_weight": profile.get("weight") or profile.get("bodyWeight"),
        "profile": {
            "nickname": profile.get("nickName") or profile.get("nickname"),
            "unit": profile.get("unit"),
            "height": profile.get("height"),
            "weight": profile.get("weight") or profile.get("bodyWeight"),
        },
    }


class SpeedianceClient:
    """Async Speediance Cloud client used by the Home Assistant Add-on."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        email: str = "",
        password: str = "",
        region: str = "Global",
        unit: str = "kg",
        device_model: str = "gym_monster_3",
        device_type: int = 1,
        client_type: str = "nano",
        timezone_name: str = "Australia/Sydney",
        user_id: str = "",
        token: str = "",
    ) -> None:
        self._session = session
        self.email = email
        self.password = password
        self.region = region if region in REGION_HOSTS else "Global"
        self.unit = unit
        self.device_model = device_model
        self.device_type = int(device_type)
        self.client_type = client_type if client_type in LOGIN_CLIENT_TYPES else "nano"
        self.timezone_name = timezone_name
        self.user_id = user_id
        self.token = token
        self.last_debug_info: dict[str, Any] = {}
        self._auth_lock = asyncio.Lock()

    @property
    def host(self) -> str:
        return REGION_HOSTS.get(self.region, REGION_HOSTS["Global"])

    @property
    def base_url(self) -> str:
        return f"https://{self.host}"

    @property
    def is_authenticated(self) -> bool:
        return bool(self.user_id and self.token)

    def _build_headers(self, *, include_auth: bool = True) -> dict[str, str]:
        headers = {
            "Host": self.host,
            "Timestamp": str(int(time.time() * 1000)),
            "Versioncode": DEFAULT_VERSION_CODE,
            "Mobiledevices": DEFAULT_MOBILE_DEVICES,
            "Content-Type": "application/json",
            "User-Agent": "Dart/3.9 (dart:io)",
            "App_type": "SOFTWARE",
            **format_timezone_headers(self.timezone_name),
            "Accept-Language": "en",
        }
        if include_auth:
            headers["App_user_id"] = str(self.user_id)
            headers["Token"] = self.token
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        retry_on_auth: bool = True,
        allow_500_empty: bool = False,
    ) -> Any:
        url = f"{self.base_url}{path}"
        req_headers = headers if headers is not None else self._build_headers(include_auth=True)
        timeout = aiohttp.ClientTimeout(total=30)

        try:
            async with self._session.request(
                method, url, params=params, json=json_body, headers=req_headers, timeout=timeout
            ) as resp:
                status = resp.status
                raw_text = await resp.text()
                try:
                    parsed: Any = await resp.json(content_type=None)
                except Exception:
                    parsed = raw_text[:500]
        except aiohttp.ClientError as err:
            self.last_debug_info = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "method": method,
                "url": url,
                "error": str(err),
            }
            raise SpeedianceError(f"Network error: {err}") from err

        self.last_debug_info = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "method": method,
            "url": url,
            "status": status,
            "api_code": parsed.get("code") if isinstance(parsed, dict) else None,
            "api_message": parsed.get("message") if isinstance(parsed, dict) else None,
        }

        if allow_500_empty and status >= 500:
            return None

        if isinstance(parsed, dict):
            code = parsed.get("code")
            message = parsed.get("message") or f"Speediance API error (code {code})"
            displaced = code == 90 and self.client_type in RELOGIN_ON_DISPLACEMENT
            if code == 91 or displaced or status == 401:
                if retry_on_auth and self.email and self.password:
                    await self.login()
                    return await self._request(
                        method,
                        path,
                        params=params,
                        json_body=json_body,
                        headers=self._build_headers(include_auth=True),
                        retry_on_auth=False,
                        allow_500_empty=allow_500_empty,
                    )
                raise SpeedianceAuthError(message)
            if code in (98, 1002):
                raise SpeedianceProtocolError(f"{message} (code {code})")
            if code not in (None, 0):
                if allow_500_empty:
                    return None
                raise SpeedianceError(f"{message} (code {code})")
            return parsed.get("data")

        if status == 401:
            if retry_on_auth and self.email and self.password:
                await self.login()
                return await self._request(
                    method,
                    path,
                    params=params,
                    json_body=json_body,
                    headers=self._build_headers(include_auth=True),
                    retry_on_auth=False,
                    allow_500_empty=allow_500_empty,
                )
            raise SpeedianceAuthError("Unauthorized")
        if status >= 400:
            raise SpeedianceError(f"HTTP {status}: {raw_text[:200]}")
        return parsed

    async def login(self, email: str | None = None, password: str | None = None) -> dict[str, Any]:
        async with self._auth_lock:
            user_email = email if email is not None else self.email
            user_password = password if password is not None else self.password
            if not user_email or not user_password:
                raise SpeedianceAuthError("Email and password are required")
            self.email = user_email
            self.password = user_password

            login_headers = self._build_headers(include_auth=False)
            app_type, ver = LOGIN_CLIENT_TYPES[self.client_type]
            login_headers["App_type"] = app_type
            login_headers["Versioncode"] = ver

            verify_data = await self._request(
                "POST",
                "/api/app/v2/login/verifyIdentity",
                json_body={"type": 2, "userIdentity": user_email},
                headers=login_headers,
                retry_on_auth=False,
            )
            if isinstance(verify_data, dict):
                if verify_data.get("isExist") is False:
                    raise SpeedianceAuthError("Account does not exist in this region")
                if verify_data.get("hasPwd") is False:
                    raise SpeedianceAuthError(
                        "Account has no password set (SSO). Set a password in the Speediance app first."
                    )

            data = await self._request(
                "POST",
                "/api/app/v2/login/byPass",
                json_body={"userIdentity": user_email, "password": user_password, "type": 2},
                headers=login_headers,
                retry_on_auth=False,
            )
            if not isinstance(data, dict) or not data.get("token") or not data.get("appUserId"):
                raise SpeedianceAuthError("Speediance login succeeded without token/appUserId")
            self.token = str(data["token"])
            self.user_id = str(data["appUserId"])
            return {"user_id": self.user_id, "token": self.token}

    async def ensure_authenticated(self) -> None:
        if not self.is_authenticated:
            await self.login()

    async def logout(self) -> None:
        if self.is_authenticated:
            try:
                await self._request("POST", "/api/app/login/logout", retry_on_auth=False)
            except SpeedianceError:
                pass
        self.token = ""
        self.user_id = ""

    async def get_profile(self) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request("GET", "/api/app/userinfo/info")
        return data if isinstance(data, dict) else {}

    async def probe_device_types(self, candidates: list[int] | None = None) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        results: list[dict[str, Any]] = []
        for dtype in candidates or [1, 2, 3, 4, 5]:
            try:
                tabs = await self._request("GET", "/api/app/actionLibraryTab/list", params={"deviceType": dtype})
                workouts = await self._request(
                    "GET",
                    "/api/app/v4/customTrainingTemplate/appPage",
                    params={"pageNo": 1, "pageSize": -1, "deviceTypes": dtype},
                )
                results.append(
                    {
                        "device_type": dtype,
                        "category_count": len(tabs) if isinstance(tabs, list) else 0,
                        "categories": [t.get("name") for t in (tabs or [])[:6] if isinstance(t, dict)],
                        "workout_count": len(workouts) if isinstance(workouts, list) else 0,
                    }
                )
            except SpeedianceError as err:
                results.append({"device_type": dtype, "error": str(err)})
        return results

    async def fetch_full_library(self) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        categories = await self._request(
            "GET", "/api/app/actionLibraryTab/list", params={"deviceType": self.device_type}
        )
        if not isinstance(categories, list):
            return []

        unique: dict[int, dict[str, Any]] = {}
        for cat in categories:
            tab_id = cat.get("id")
            if tab_id is None:
                continue
            groups = await self._request(
                "GET",
                "/api/app/actionLibraryGroup/trainingPartGroup",
                params={"tabId": tab_id, "deviceTypeList": self.device_type},
            )
            for mg in groups or []:
                mname = mg.get("name") or mg.get("trainingPartName") or ""
                for action in mg.get("actionLibraryGroupList") or []:
                    ex_id = action.get("id")
                    if ex_id is None or ex_id in unique:
                        continue
                    action["category_id"] = tab_id
                    action["category_name"] = cat.get("name", "")
                    action["muscle_group"] = mname
                    unique[ex_id] = action

        all_ids = list(unique.keys())
        detailed: list[dict[str, Any]] = []
        for i in range(0, len(all_ids), 50):
            chunk = all_ids[i : i + 50]
            query = "&".join(f"ids={gid}" for gid in chunk)
            batch = await self._request("GET", f"/api/app/actionLibraryGroup/list?{query}")
            for item in batch or []:
                orig = unique.get(item.get("id"), {})
                item["category_id"] = orig.get("category_id")
                item["category_name"] = orig.get("category_name", "")
                if not item.get("muscle_group"):
                    item["muscle_group"] = orig.get("muscle_group", "")
                detailed.append(item)
        return detailed

    async def get_user_workouts(self) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/v4/customTrainingTemplate/appPage",
            params={"pageNo": 1, "pageSize": -1, "deviceTypes": self.device_type},
        )
        return data if isinstance(data, list) else []

    async def get_workout_detail(self, code: str) -> dict[str, Any] | None:
        await self.ensure_authenticated()
        data = await self._request(
            "GET", "/api/app/v3/customTrainingTemplate/detailByCode", params={"code": code}
        )
        return data if isinstance(data, dict) else None

    async def delete_workout(self, template_id: int | str) -> bool:
        await self.ensure_authenticated()
        await self._request("DELETE", "/api/app/customTrainingTemplate", params={"ids": str(template_id)})
        return True

    async def save_workout(
        self, name: str, exercises: list[dict[str, Any]], *, template_id: int | None = None
    ) -> dict[str, Any]:
        await self.ensure_authenticated()
        if not name.strip() or not exercises:
            raise SpeedianceError("Workout name and at least one exercise are required")

        group_ids = list({int(ex.get("group_id") or ex.get("groupId") or ex["id"]) for ex in exercises})
        query = "&".join(f"ids={gid}" for gid in group_ids)
        batch = await self._request("GET", f"/api/app/actionLibraryGroup/list?{query}")
        detail_map = {int(d["id"]): d for d in (batch or []) if isinstance(d, dict) and d.get("id") is not None}

        action_library_list: list[dict[str, Any]] = []
        total_capacity = 0.0

        for ex in exercises:
            group_id = int(ex.get("group_id") or ex.get("groupId") or ex["id"])
            detail = detail_map.get(group_id)
            if detail is None:
                detail = await self._request(
                    "GET", f"/api/app/actionLibraryGroup/{group_id}", params={"isDisplay": 1}
                ) or {}
                detail_map[group_id] = detail

            variants = detail.get("actionLibraryList") or []
            variant_id = ex.get("variant_id") or ex.get("actionLibraryId") or (variants[0].get("id") if variants else None)
            if not variant_id:
                raise SpeedianceError(f"No actionLibraryId found for exercise {group_id}")

            raw_preset = ex.get("preset_id") if "preset_id" in ex else ex.get("presetId", -1)
            preset_id = int(raw_preset) if raw_preset is not None else -1
            data_stat_type = int(
                ex.get("data_stat_type")
                if ex.get("data_stat_type") is not None
                else (detail.get("dataStatType") or 0)
            )
            is_unilateral = detail.get("isLeftRight") == 1
            expanded = bool(ex.get("is_unilateral_expanded") or ex.get("isUnilateralExpanded"))
            raw_sets = ex.get("sets") or []
            sets_to_encode = [s for s in raw_sets for _ in (range(2) if (is_unilateral and not expanded) else range(1))]

            reps_l, w_l, cnt_l, brk_l, mode_l, lr_l, lvl_l, comp_l, cm_l, ct_l = (
                [], [], [], [], [], [], [], [], [], []
            )
            set_cap = 0.0

            for idx, s in enumerate(sets_to_encode):
                reps = int(s.get("reps") or 0)
                wval = float(s.get("weight") or 0)
                mode = int(s.get("mode") or 1)
                rest = int(s.get("rest") if s.get("rest") is not None else 60)
                unit = str(s.get("unit", "reps")).lower()

                lr_l.append(("1" if idx % 2 == 0 else "2") if is_unilateral else "0")
                reps_l.append(str(reps))
                brk_l.append(str(rest))
                mode_l.append(str(mode))

                if data_stat_type == 6:
                    lvl_l.append(str(max(VITA_LEVEL_MIN, int(s.get("level") or wval or VITA_LEVEL_MIN))))
                    w_l.append("0")
                else:
                    lvl_l.append("0")
                    if preset_id == -1:
                        w_l.append(f"{wval:.1f}")
                        set_cap += reps * wval
                    else:
                        w_l.append("3.5")
                        cnt_l.append(str(int(wval)))
                        set_cap += reps * wval * 2.2

                cm_l.append("2" if unit == "sec" else "1")
                ct_l.append("2" if unit == "sec" else "1")
                comp_l.append("1")

            total_capacity += set_cap
            counter = ",".join(cnt_l) if preset_id != -1 else ""
            action_library_list.append(
                {
                    "groupId": group_id,
                    "actionLibraryId": int(variant_id),
                    "templatePresetId": preset_id,
                    "setsAndReps": ",".join(reps_l),
                    "breakTime": ",".join(brk_l),
                    "breakTime2": ",".join(brk_l),
                    "sportMode": ",".join(mode_l),
                    "leftRight": ",".join(lr_l),
                    "selectCompletionMethod": ",".join(comp_l),
                    "completionMethod": ",".join(cm_l),
                    "countType": ",".join(ct_l),
                    "weights": ",".join(w_l),
                    "counterweight2": counter,
                    "counterweight": counter,
                    "level": ",".join(lvl_l),
                    "capacity": round(set_cap, 1),
                }
            )

        payload: dict[str, Any] = {
            "name": name.strip(),
            "actionLibraryList": action_library_list,
            "totalCapacity": round(total_capacity, 1),
            "deviceType": self.device_type,
            "bgColor": 0,
        }
        if template_id is not None:
            payload["id"] = int(template_id)

        result = await self._request("POST", "/api/app/v2/customTrainingTemplate", json_body=payload)
        return result if isinstance(result, dict) else {"result": result, "name": payload["name"]}

    async def get_calendar_month(self, year_month: str) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/v5/trainingCalendar/monthNew",
            params={"date": year_month, "selectedDeviceType": self.device_type},
        )
        return data if isinstance(data, list) else []

    async def schedule_workout(self, day_str: str, template_code: str, *, schedule: bool = True) -> bool:
        await self.ensure_authenticated()
        await self._request(
            "POST",
            "/api/app/templateReservation",
            json_body={
                "status": 1 if schedule else 0,
                "deviceType": self.device_type,
                "thatDay": day_str,
                "templateCode": template_code,
            },
        )
        return True

    async def get_training_records(self, start_date: str, end_date: str) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/mobile/v2/report/userTrainingDataRecord",
            params={"startDate": start_date, "endDate": end_date},
        )
        return data if isinstance(data, list) else []

    async def get_training_detail(self, training_id: int | str, training_type: str = "custom") -> Any:
        await self.ensure_authenticated()
        if training_type == "manual":
            return []
        route = {
            "course": "courseTrainingInfoDetail",
            "ai": "aiCourseTrainingInfoDetail",
            "free": "freeTraining",
            "free_detail": "freeTrainingDetail",
        }.get(training_type, "cttTrainingInfoDetail")
        data = await self._request("GET", f"/api/app/trainingInfo/{route}/{training_id}")
        return data if data is not None else []

    async def get_muscle_fatigue(self) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET", "/api/app/userDataStat/trainingPartFatigueInfo", allow_500_empty=True
        )
        return data if isinstance(data, list) else []

    async def get_health_score(self) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET", "/api/mobile/userHealth/newIndex/healthScore", allow_500_empty=True
        )
        return data if isinstance(data, dict) else {}

    async def get_recovery(self, day_str: str | None = None) -> dict[str, Any]:
        await self.ensure_authenticated()
        target = day_str or date.today().isoformat()
        data = await self._request(
            "GET",
            "/api/mobile/userHealth/recovery/detailByDate",
            params={"dateStr": target},
            allow_500_empty=True,
        )
        return data if isinstance(data, dict) else {}

    async def get_sleep(self, day_str: str | None = None) -> dict[str, Any]:
        await self.ensure_authenticated()
        target = day_str or date.today().isoformat()
        data = await self._request(
            "GET",
            "/api/mobile/userHealth/sleep",
            params={"dateStr": target},
            allow_500_empty=True,
        )
        return data if isinstance(data, dict) else {}
