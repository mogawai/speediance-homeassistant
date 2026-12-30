"""Async Speediance Cloud API client and Add-on bridge client."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import logging
import time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from .const import (
    DEFAULT_CLIENT_TYPE,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_MOBILE_DEVICES,
    DEFAULT_REGION,
    DEFAULT_UNIT,
    DEFAULT_VERSION_CODE,
    LOGIN_CLIENT_TYPES,
    REGION_HOSTS,
    RELOGIN_ON_DISPLACEMENT,
    VITA_LEVEL_MIN,
)

_LOGGER = logging.getLogger(__name__)


class SpeedianceError(Exception):
    """Base exception for Speediance API errors."""


class SpeedianceAuthError(SpeedianceError):
    """Raised when Speediance credentials are invalid or expired."""


class SpeedianceProtocolError(SpeedianceError):
    """Raised when Speediance rejects the request shape (e.g. code 1002 or 98)."""


def format_timezone_headers(tz_name: str | None = None) -> dict[str, str]:
    """Return Speediance-compatible Timezone and Utc_offset headers.

    Speediance parses IANA timezone names (e.g. 'Australia/Sydney') and 'GMT±hh:mm',
    while silently ignoring 'UTC±hh:mm' or bare '±hh:mm'.
    """
    tzinfo = None
    resolved_name = tz_name or ""
    if resolved_name:
        try:
            tzinfo = ZoneInfo(resolved_name)
        except ZoneInfoNotFoundError:
            tzinfo = None

    now = datetime.now(tzinfo) if tzinfo else datetime.now().astimezone()
    offset = now.utcoffset()
    total_seconds = int(offset.total_seconds()) if offset is not None else 0
    sign = "+" if total_seconds >= 0 else "-"
    abs_seconds = abs(total_seconds)
    hh = abs_seconds // 3600
    mm = (abs_seconds % 3600) // 60
    utc_offset = f"{sign}{hh:02d}{mm:02d}"
    header_tz = resolved_name if tzinfo is not None else f"GMT{sign}{hh:02d}:{mm:02d}"

    return {
        "Timezone": header_tz,
        "Utc_offset": utc_offset,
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
    """Normalize Speediance completed session detail into clean per-exercise summaries.

    Respects verified Speediance wire semantics:
    - completionMethod: 1=reps, 0/2=duration(sec), 5=timed/Vita (reps inside sec window)
    - Dual-cable exercises: prefer leftWeights/rightWeights over derived top-level weights
    - Ragged telemetry arrays: summarize each channel independently; never zip by index
    """
    if isinstance(raw_detail, dict):
        # Free Lift / quick training shape
        action_list = raw_detail.get("actionList") or raw_detail.get("trainingInfoDetailList")
        if isinstance(action_list, list):
            items = action_list
        else:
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

            # Prefer side arrays on dual-cable movements to avoid tension spike artifacts
            if left_w and right_w:
                avg_left = sum(left_w) / len(left_w)
                avg_right = sum(right_w) / len(right_w)
                effective_weight = round(avg_left + avg_right, 2)
                peak_weight = round(max(left_w) + max(right_w), 2)
            elif left_w:
                effective_weight = round(sum(left_w) / len(left_w), 2)
                peak_weight = round(max(left_w), 2)
            elif right_w:
                effective_weight = round(sum(right_w) / len(right_w), 2)
                peak_weight = round(max(right_w), 2)
            elif fallback_w:
                effective_weight = round(sum(fallback_w) / len(fallback_w), 2)
                peak_weight = round(max(fallback_w), 2)
            else:
                effective_weight = float(rep_set.get("weight") or 0)
                peak_weight = effective_weight

            watts_all = left_watts + right_watts
            speed_all = left_speed + right_speed
            rom_all = left_rom + right_rom

            set_volume = 0.0
            if not skipped and data_stat_type != 6:
                rep_basis = finished_count if completion_method in (1, 5) else 1
                set_volume = round(effective_weight * rep_basis, 1)

            max_weight = max(max_weight, peak_weight)
            total_volume += set_volume

            sets_out.append(
                {
                    "set_index": idx + 1,
                    "completion_method": completion_method,
                    "target": target_count,
                    "target_unit": "reps" if completion_method == 1 else "sec",
                    "finished_reps": finished_count,
                    "duration_sec": elapsed_sec,
                    "skipped": skipped,
                    "weight": effective_weight,
                    "peak_weight": peak_weight,
                    "level": rep_set.get("level"),
                    "avg_watts": round(sum(watts_all) / len(watts_all), 1) if watts_all else None,
                    "peak_watts": round(max(watts_all), 1) if watts_all else None,
                    "avg_speed_ms": round(sum(speed_all) / len(speed_all), 2) if speed_all else None,
                    "avg_rom_m": round(sum(rom_all) / len(rom_all), 2) if rom_all else None,
                    "left_right": rep_set.get("leftRight"),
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


class SpeedianceApiClient:
    """Async HTTP client for Speediance's private cloud API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str = "",
        password: str = "",
        *,
        region: str = DEFAULT_REGION,
        unit: str = DEFAULT_UNIT,
        device_type: int = DEFAULT_DEVICE_TYPE,
        client_type: str = DEFAULT_CLIENT_TYPE,
        timezone_name: str | None = None,
        user_id: str = "",
        token: str = "",
        version_code: str = DEFAULT_VERSION_CODE,
        request_timeout: float = 30.0,
    ) -> None:
        self._session = session
        self.email = email
        self.password = password
        self.region = region if region in REGION_HOSTS else DEFAULT_REGION
        self.unit = unit
        self.device_type = int(device_type)
        self.client_type = client_type if client_type in LOGIN_CLIENT_TYPES else DEFAULT_CLIENT_TYPE
        self.timezone_name = timezone_name
        self.user_id = user_id
        self.token = token
        self.version_code = version_code
        self.request_timeout = request_timeout
        self.last_debug_info: dict[str, Any] = {}
        self._auth_lock = asyncio.Lock()
        self._library_cache: list[dict[str, Any]] | None = None
        self._library_fetched_at: float = 0.0

    @property
    def host(self) -> str:
        return REGION_HOSTS.get(self.region, REGION_HOSTS[DEFAULT_REGION])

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
            "Versioncode": self.version_code,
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
        allow_server_500_empty: bool = False,
    ) -> Any:
        """Execute an HTTP request against the Speediance API with auth retry."""
        url = f"{self.base_url}{path}"
        req_headers = headers if headers is not None else self._build_headers(include_auth=True)
        timeout = aiohttp.ClientTimeout(total=self.request_timeout)

        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=req_headers,
                timeout=timeout,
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
            raise SpeedianceError(f"Network error talking to Speediance: {err}") from err

        # Redact sensitive auth tokens in debug output
        safe_headers = {
            k: ("***" if k.lower() in {"token", "authorization"} else v)
            for k, v in req_headers.items()
        }
        safe_body = (
            {**json_body, "password": "***"}
            if isinstance(json_body, dict) and "password" in json_body
            else json_body
        )
        self.last_debug_info = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "method": method,
            "url": url,
            "status": status,
            "request_headers": safe_headers,
            "request_body": safe_body,
            "api_code": parsed.get("code") if isinstance(parsed, dict) else None,
            "api_message": parsed.get("message") if isinstance(parsed, dict) else None,
        }

        if allow_server_500_empty and status >= 500:
            return None

        if isinstance(parsed, dict):
            code = parsed.get("code")
            message = parsed.get("message") or f"Speediance API error (code {code})"

            displaced = code == 90 and self.client_type in RELOGIN_ON_DISPLACEMENT
            if code == 91 or displaced or status == 401:
                if retry_on_auth and self.email and self.password:
                    _LOGGER.info(
                        "Speediance token expired/displaced (code=%s, status=%s); re-authenticating on slot '%s'",
                        code,
                        status,
                        self.client_type,
                    )
                    await self.login()
                    return await self._request(
                        method,
                        path,
                        params=params,
                        json_body=json_body,
                        headers=self._build_headers(include_auth=True),
                        retry_on_auth=False,
                        allow_server_500_empty=allow_server_500_empty,
                    )
                raise SpeedianceAuthError(message)

            if code in (98, 1002):
                raise SpeedianceProtocolError(f"{message} (code {code})")

            if code not in (None, 0):
                if allow_server_500_empty:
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
                    allow_server_500_empty=allow_server_500_empty,
                )
            raise SpeedianceAuthError("Unauthorized (HTTP 401)")

        if status >= 400:
            raise SpeedianceError(f"HTTP {status}: {raw_text[:200]}")

        return parsed

    async def login(
        self,
        email: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        """Authenticate against Speediance using the configured client slot."""
        async with self._auth_lock:
            user_email = email if email is not None else self.email
            user_password = password if password is not None else self.password
            if not user_email or not user_password:
                raise SpeedianceAuthError("Speediance email and password are required")

            self.email = user_email
            self.password = user_password

            login_headers = self._build_headers(include_auth=False)
            app_type, version_code = LOGIN_CLIENT_TYPES[self.client_type]
            login_headers["App_type"] = app_type
            login_headers["Versioncode"] = version_code

            # Step 1: verifyIdentity
            verify_data = await self._request(
                "POST",
                "/api/app/v2/login/verifyIdentity",
                json_body={"type": 2, "userIdentity": user_email},
                headers=login_headers,
                retry_on_auth=False,
            )
            if isinstance(verify_data, dict):
                if verify_data.get("isExist") is False:
                    raise SpeedianceAuthError(
                        "Speediance account does not exist in this region. "
                        "Check your email and region (Global vs EU)."
                    )
                if verify_data.get("hasPwd") is False:
                    raise SpeedianceAuthError(
                        "Account uses SSO without a password. "
                        "Set a password once in the official Speediance mobile app."
                    )

            # Step 2: byPass (password login)
            login_data = await self._request(
                "POST",
                "/api/app/v2/login/byPass",
                json_body={"userIdentity": user_email, "password": user_password, "type": 2},
                headers=login_headers,
                retry_on_auth=False,
            )
            if not isinstance(login_data, dict):
                raise SpeedianceAuthError("Unexpected login response from Speediance")

            token = login_data.get("token")
            user_id = login_data.get("appUserId")
            if not token or not user_id:
                raise SpeedianceAuthError("Missing token or appUserId in Speediance login response")

            self.token = str(token)
            self.user_id = str(user_id)
            return {
                "user_id": self.user_id,
                "token": self.token,
                "client_type": self.client_type,
                "region": self.region,
            }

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

    # ── Profile & Diagnostics ─────────────────────────────────────────────────

    async def get_profile(self) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request("GET", "/api/app/userinfo/info")
        return data if isinstance(data, dict) else {}

    async def probe_device_types(self, candidates: list[int] | None = None) -> list[dict[str, Any]]:
        """Probe Speediance deviceType IDs to see which tabs/workouts each returns.

        Helpful for newly launched hardware like Gym Monster 3 / Ultra.
        """
        await self.ensure_authenticated()
        results: list[dict[str, Any]] = []
        for dtype in candidates or [1, 2, 3, 4, 5]:
            try:
                tabs = await self._request(
                    "GET",
                    "/api/app/actionLibraryTab/list",
                    params={"deviceType": dtype},
                )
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

    # ── Exercise Library ──────────────────────────────────────────────────────

    async def get_categories(self, device_type: int | None = None) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        dtype = int(device_type if device_type is not None else self.device_type)
        data = await self._request(
            "GET",
            "/api/app/actionLibraryTab/list",
            params={"deviceType": dtype},
        )
        return data if isinstance(data, list) else []

    async def get_batch_exercise_details(self, group_ids: list[int | str]) -> list[dict[str, Any]]:
        if not group_ids:
            return []
        await self.ensure_authenticated()
        query = "&".join(f"ids={gid}" for gid in group_ids)
        data = await self._request("GET", f"/api/app/actionLibraryGroup/list?{query}")
        return data if isinstance(data, list) else []

    async def get_exercise_detail(self, exercise_id: int | str) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            f"/api/app/actionLibraryGroup/{exercise_id}",
            params={"isDisplay": 1},
        )
        return data if isinstance(data, dict) else {}

    async def get_library(self, *, force_refresh: bool = False, max_age_sec: float = 86400.0) -> list[dict[str, Any]]:
        """Download and cache the full exercise library for the configured device_type."""
        if (
            not force_refresh
            and self._library_cache is not None
            and (time.monotonic() - self._library_fetched_at) < max_age_sec
        ):
            return self._library_cache

        await self.ensure_authenticated()
        categories = await self.get_categories()
        unique_exercises: dict[int, dict[str, Any]] = {}

        for category in categories:
            tab_id = category.get("id")
            if tab_id is None:
                continue
            groups = await self._request(
                "GET",
                "/api/app/actionLibraryGroup/trainingPartGroup",
                params={"tabId": tab_id, "deviceTypeList": self.device_type},
            )
            if not isinstance(groups, list):
                continue
            for muscle_group in groups:
                muscle_name = muscle_group.get("name") or muscle_group.get("trainingPartName") or ""
                for action in muscle_group.get("actionLibraryGroupList") or []:
                    ex_id = action.get("id")
                    if ex_id is None or ex_id in unique_exercises:
                        continue
                    action["category_id"] = tab_id
                    action["category_name"] = category.get("name", "")
                    action["muscle_group"] = muscle_name
                    unique_exercises[ex_id] = action

        all_ids = list(unique_exercises.keys())
        detailed: list[dict[str, Any]] = []
        chunk_size = 50
        for start in range(0, len(all_ids), chunk_size):
            chunk = all_ids[start : start + chunk_size]
            details = await self.get_batch_exercise_details(chunk)
            for item in details:
                ex_id = item.get("id")
                orig = unique_exercises.get(ex_id, {})
                item["category_id"] = orig.get("category_id")
                item["category_name"] = orig.get("category_name", "")
                if not item.get("muscle_group"):
                    item["muscle_group"] = orig.get("muscle_group", "")
                detailed.append(item)

        self._library_cache = detailed
        self._library_fetched_at = time.monotonic()
        return detailed

    async def search_exercises(
        self,
        query: str = "",
        *,
        category: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Search cached Speediance exercise library by name, muscle, or category."""
        library = await self.get_library()
        q = query.strip().lower()
        cat_filter = (category or "").strip().lower()
        matches: list[dict[str, Any]] = []
        for ex in library:
            title = str(ex.get("title") or ex.get("name") or "")
            cat_name = str(ex.get("category_name") or "")
            muscle = str(ex.get("muscle_group") or ex.get("mainMuscleName") or "")
            if cat_filter and cat_filter not in cat_name.lower():
                continue
            if q and q not in f"{title} {cat_name} {muscle}".lower():
                continue
            matches.append(
                {
                    "id": ex.get("id"),
                    "title": title,
                    "category": cat_name,
                    "muscle_group": muscle,
                    "is_unilateral": ex.get("isLeftRight") == 1,
                    "data_stat_type": int(ex.get("dataStatType") or 0),
                    "recommended_weight_kg": ex.get("recommendedWeight"),
                    "recommended_level": ex.get("recommendedLevel"),
                    "img": ex.get("img") or ex.get("picture"),
                }
            )
            if len(matches) >= limit:
                break
        return matches

    # ── Custom Workouts ───────────────────────────────────────────────────────

    async def get_user_workouts(self) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/v4/customTrainingTemplate/appPage",
            params={"pageNo": 1, "pageSize": -1, "deviceTypes": self.device_type},
        )
        return data if isinstance(data, list) else []

    async def get_workout_detail(self, template_code: str) -> dict[str, Any] | None:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/v3/customTrainingTemplate/detailByCode",
            params={"code": template_code},
        )
        return data if isinstance(data, dict) else None

    async def delete_workout(self, template_id: int | str) -> bool:
        await self.ensure_authenticated()
        await self._request(
            "DELETE",
            "/api/app/customTrainingTemplate",
            params={"ids": str(template_id)},
        )
        return True

    @staticmethod
    def _select_variant_id(detail: dict[str, Any]) -> int | None:
        variants = detail.get("actionLibraryList") or []
        if not variants:
            return None
        first_id = variants[0].get("id")
        return int(first_id) if first_id is not None else None

    async def save_workout(
        self,
        name: str,
        exercises: list[dict[str, Any]],
        *,
        template_id: int | None = None,
        bg_color: int = 0,
    ) -> dict[str, Any]:
        """Create (template_id=None) or update a custom workout on the Speediance account.

        Each item in `exercises` accepts:
          - group_id (or groupId / id): Speediance exercise group ID
          - variant_id (optional): specific actionLibraryId
          - preset_id (optional, default -1 for custom weight, >=0 for RM preset)
          - data_stat_type (optional, 6 for Vita level-based exercises)
          - is_unilateral_expanded (optional bool): if True, sets already alternate L/R
          - sets: list of {reps, weight, mode (1..4), rest (sec), unit ('reps'|'sec')}
        """
        await self.ensure_authenticated()
        if not name.strip():
            raise SpeedianceError("Workout name cannot be empty")
        if not exercises:
            raise SpeedianceError("Workout must contain at least one exercise")

        group_ids = list({int(ex.get("group_id") or ex.get("groupId") or ex["id"]) for ex in exercises})
        details = await self.get_batch_exercise_details(group_ids)
        detail_map: dict[int, dict[str, Any]] = {
            int(d["id"]): d for d in details if isinstance(d, dict) and d.get("id") is not None
        }

        action_library_list: list[dict[str, Any]] = []
        total_capacity = 0.0

        for ex in exercises:
            group_id = int(ex.get("group_id") or ex.get("groupId") or ex["id"])
            detail = detail_map.get(group_id)
            if detail is None:
                detail = await self.get_exercise_detail(group_id)
                detail_map[group_id] = detail

            variant_id = ex.get("variant_id") or ex.get("actionLibraryId")
            real_variant_id = int(variant_id) if variant_id else self._select_variant_id(detail)
            if not real_variant_id:
                raise SpeedianceError(f"Could not resolve variant ID for exercise group {group_id}")

            raw_preset = ex.get("preset_id") if "preset_id" in ex else ex.get("presetId", -1)
            preset_id = int(raw_preset) if raw_preset is not None else -1
            data_stat_type = int(
                ex.get("data_stat_type")
                if ex.get("data_stat_type") is not None
                else (detail.get("dataStatType") or 0)
            )
            is_unilateral = detail.get("isLeftRight") == 1
            unilateral_expanded = bool(
                ex.get("is_unilateral_expanded") or ex.get("isUnilateralExpanded")
            )

            raw_sets = ex.get("sets") or []
            if not raw_sets:
                raise SpeedianceError(f"Exercise {group_id} must have at least one set")

            # Expand unilateral exercises into paired L/R entries unless already expanded
            sets_to_encode: list[dict[str, Any]] = []
            if is_unilateral and not unilateral_expanded:
                for s in raw_sets:
                    sets_to_encode.append(s)
                    sets_to_encode.append(s)
            else:
                sets_to_encode = list(raw_sets)

            reps_list: list[str] = []
            weights_list: list[str] = []
            counter_list: list[str] = []
            break_list: list[str] = []
            mode_list: list[str] = []
            left_right_list: list[str] = []
            level_list: list[str] = []
            completion_list: list[str] = []
            completion_method_list: list[str] = []
            count_type_list: list[str] = []
            set_capacity = 0.0

            for idx, s in enumerate(sets_to_encode):
                reps = int(s.get("reps") or 0)
                weight_val = float(s.get("weight") or 0)
                mode = int(s.get("mode") or 1)
                rest = int(s.get("rest") if s.get("rest") is not None else 60)
                unit = str(s.get("unit", "reps")).lower()

                left_right_list.append(("1" if idx % 2 == 0 else "2") if is_unilateral else "0")
                reps_list.append(str(reps))
                break_list.append(str(rest))
                mode_list.append(str(mode))

                if data_stat_type == 6:
                    # Vita: level CSV without upper clamp, weights sent as 0
                    level_val = max(VITA_LEVEL_MIN, int(s.get("level") or weight_val or VITA_LEVEL_MIN))
                    level_list.append(str(level_val))
                    weights_list.append("0")
                else:
                    level_list.append("0")
                    if preset_id == -1:
                        # Account native unit verbatim — no conversion
                        weights_list.append(f"{weight_val:.1f}")
                        set_capacity += reps * weight_val
                    else:
                        weights_list.append("3.5")
                        counter_list.append(str(int(weight_val)))
                        set_capacity += reps * weight_val * 2.2

                if unit == "sec":
                    completion_method_list.append("2")
                    count_type_list.append("2")
                else:
                    completion_method_list.append("1")
                    count_type_list.append("1")
                completion_list.append("1")

            total_capacity += set_capacity
            final_counter = ",".join(counter_list) if preset_id != -1 else ""

            action_library_list.append(
                {
                    "groupId": group_id,
                    "actionLibraryId": real_variant_id,
                    "templatePresetId": preset_id,
                    "setsAndReps": ",".join(reps_list),
                    "breakTime": ",".join(break_list),
                    "breakTime2": ",".join(break_list),
                    "sportMode": ",".join(mode_list),
                    "leftRight": ",".join(left_right_list),
                    "selectCompletionMethod": ",".join(completion_list),
                    "completionMethod": ",".join(completion_method_list),
                    "countType": ",".join(count_type_list),
                    "weights": ",".join(weights_list),
                    "counterweight2": final_counter,
                    "counterweight": final_counter,
                    "level": ",".join(level_list),
                    "capacity": round(set_capacity, 1),
                }
            )

        payload: dict[str, Any] = {
            "name": name.strip(),
            "actionLibraryList": action_library_list,
            "totalCapacity": round(total_capacity, 1),
            "deviceType": self.device_type,
            "bgColor": int(bg_color),
        }
        if template_id is not None:
            payload["id"] = int(template_id)

        result = await self._request(
            "POST",
            "/api/app/v2/customTrainingTemplate",
            json_body=payload,
        )
        return result if isinstance(result, dict) else {"result": result, "name": payload["name"]}

    # ── Calendar & Scheduling ─────────────────────────────────────────────────

    async def get_calendar_month(self, year_month: str) -> list[dict[str, Any]]:
        """Fetch calendar entries for 'YYYY-MM'."""
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/v5/trainingCalendar/monthNew",
            params={"date": year_month, "selectedDeviceType": self.device_type},
        )
        return data if isinstance(data, list) else []

    async def schedule_workout(self, day_str: str, template_code: str, *, schedule: bool = True) -> bool:
        """Schedule (schedule=True -> status=1) or unschedule (status=0) a custom workout on YYYY-MM-DD."""
        await self.ensure_authenticated()
        data = await self._request(
            "POST",
            "/api/app/templateReservation",
            json_body={
                "status": 1 if schedule else 0,
                "deviceType": self.device_type,
                "thatDay": day_str,
                "templateCode": template_code,
            },
        )
        return bool(data) if data is not None else True

    async def schedule_course(self, day_str: str, course_id: int | str, *, schedule: bool = True) -> bool:
        await self.ensure_authenticated()
        data = await self._request(
            "POST",
            "/api/app/courseReservation",
            json_body={
                "status": 1 if schedule else 0,
                "deviceType": self.device_type,
                "thatDay": day_str,
                "courseId": course_id,
            },
        )
        return bool(data) if data is not None else True

    # ── Training History & Telemetry ──────────────────────────────────────────

    async def get_training_records(self, start_date: str, end_date: str) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/mobile/v2/report/userTrainingDataRecord",
            params={"startDate": start_date, "endDate": end_date},
        )
        return data if isinstance(data, list) else []

    async def get_training_stats(self, start_date: str, end_date: str) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/mobile/v2/report/userTrainingDataStat",
            params={"startDate": start_date, "endDate": end_date},
        )
        return data if isinstance(data, dict) else {}

    async def get_training_detail(
        self, training_id: int | str, training_type: str = "custom"
    ) -> Any:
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

    async def get_rowing_graph(self, session_uuid: str) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request("GET", f"/api/app/boatingSkiDataGraph/{session_uuid}")
        return data if isinstance(data, dict) else {}

    # ── Muscle Fatigue, Recovery & Health ─────────────────────────────────────

    async def get_muscle_fatigue(self) -> list[dict[str, Any]]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/userDataStat/trainingPartFatigueInfo",
            allow_server_500_empty=True,
        )
        return data if isinstance(data, list) else []

    async def get_heart_rate_zones(self) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/app/userDataStat/heartRateStatIndex",
            allow_server_500_empty=True,
        )
        return data if isinstance(data, dict) else {}

    async def get_health_score(self) -> dict[str, Any]:
        await self.ensure_authenticated()
        data = await self._request(
            "GET",
            "/api/mobile/userHealth/newIndex/healthScore",
            allow_server_500_empty=True,
        )
        return data if isinstance(data, dict) else {}

    async def get_recovery(self, day_str: str | None = None) -> dict[str, Any]:
        await self.ensure_authenticated()
        target = day_str or date.today().isoformat()
        data = await self._request(
            "GET",
            "/api/mobile/userHealth/recovery/detailByDate",
            params={"dateStr": target},
            allow_server_500_empty=True,
        )
        return data if isinstance(data, dict) else {}

    async def get_sleep(self, day_str: str | None = None) -> dict[str, Any]:
        await self.ensure_authenticated()
        target = day_str or date.today().isoformat()
        data = await self._request(
            "GET",
            "/api/mobile/userHealth/sleep",
            params={"dateStr": target},
            allow_server_500_empty=True,
        )
        return data if isinstance(data, dict) else {}


class SpeedianceAddonClient:
    """Bridge client that lets the HA Custom Integration talk to the local Speediance Manager Add-on.

    Sharing the add-on's session prevents occupying a second Speediance client slot and avoids
    duplicate cloud polling.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        addon_url: str,
        *,
        token: str = "",
        addon_user_id: str = "",
        unit: str = DEFAULT_UNIT,
        request_timeout: float = 30.0,
    ) -> None:
        self._session = session
        self.addon_url = addon_url.rstrip("/")
        self.token = token
        self.addon_user_id = addon_user_id.strip()
        self.unit = unit
        self.request_timeout = request_timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.addon_user_id:
            headers["X-Speediance-User"] = self.addon_user_id
        return headers

    async def _req(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        url = f"{self.addon_url}{path}"
        timeout = aiohttp.ClientTimeout(total=self.request_timeout)
        try:
            async with self._session.request(
                method, url, params=params, json=json_body, headers=self._headers(), timeout=timeout
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status == 401:
                    raise SpeedianceAuthError(data.get("error", "Add-on authentication failed"))
                if resp.status >= 400:
                    raise SpeedianceError(data.get("error", f"Add-on HTTP {resp.status}"))
                return data
        except aiohttp.ClientError as err:
            raise SpeedianceError(f"Cannot reach Speediance Add-on at {self.addon_url}: {err}") from err

    async def get_snapshot(self) -> dict[str, Any]:
        return await self._req("GET", "/api/ha/snapshot")

    async def get_status(self) -> dict[str, Any]:
        return await self._req("GET", "/api/status")

    async def get_user_workouts(self) -> list[dict[str, Any]]:
        res = await self._req("GET", "/api/workouts")
        return res.get("workouts", []) if isinstance(res, dict) else []

    async def search_exercises(
        self, query: str = "", *, category: str | None = None, limit: int = 25
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": query, "limit": limit}
        if category:
            params["category"] = category
        res = await self._req("GET", "/api/exercises", params=params)
        return res.get("exercises", []) if isinstance(res, dict) else []

    async def save_workout(
        self, name: str, exercises: list[dict[str, Any]], *, template_id: int | None = None
    ) -> dict[str, Any]:
        if template_id is not None:
            return await self._req(
                "PUT",
                f"/api/workouts/{template_id}",
                json_body={"name": name, "exercises": exercises},
            )
        return await self._req(
            "POST",
            "/api/workouts",
            json_body={"name": name, "exercises": exercises},
        )

    async def delete_workout(self, template_id: int | str) -> bool:
        await self._req("DELETE", f"/api/workouts/{template_id}")
        return True

    async def schedule_workout(
        self, day_str: str, template_code: str, *, schedule: bool = True
    ) -> bool:
        await self._req(
            "POST",
            "/api/calendar/schedule",
            json_body={"date": day_str, "template_code": template_code, "schedule": schedule},
        )
        return True

    async def get_training_records(self, start_date: str, end_date: str) -> list[dict[str, Any]]:
        res = await self._req(
            "GET", "/api/history", params={"start_date": start_date, "end_date": end_date}
        )
        return res.get("sessions", []) if isinstance(res, dict) else []

    async def get_training_detail(
        self, training_id: int | str, training_type: str = "custom"
    ) -> Any:
        res = await self._req(
            "GET",
            f"/api/history/{training_id}",
            params={"training_type": training_type},
        )
        return res.get("exercises", []) if isinstance(res, dict) else []

    async def refresh_library(self) -> list[dict[str, Any]]:
        res = await self._req("POST", "/api/exercises/refresh")
        return res.get("exercises", []) if isinstance(res, dict) else []
