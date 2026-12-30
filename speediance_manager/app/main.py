"""Speediance Gym Manager Home Assistant Add-on Web Server (Multi-User + Gym Display).

Provides:
- Ingress-ready multi-user GM Manager & Gym Wall Display web app
- Multi-user profile management (/api/users) + unified Display Overview (/api/display/overview)
- REST API for automations, scripts, and the companion HACS Custom Integration (/api/ha/snapshot)
- Streamable HTTP MCP Server (/mcp) for Home Assistant Assist, Claude, and ChatGPT
- CSV training history export (/api/export/history.csv) & iCalendar subscription feed (/api/calendar.ics)
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
import json
import logging
import os
from pathlib import Path
import re
from typing import Any

from aiohttp import ClientSession, web

from .mcp_server import SpeedianceMCPHandler
from .speediance_client import (
    SpeedianceAuthError,
    SpeedianceClient,
    SpeedianceError,
    compute_snapshot,
    normalize_session_detail,
    parse_record_date,
)
from .store import SpeedianceStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
_LOGGER = logging.getLogger("speediance_manager")

STATIC_DIR = Path(__file__).parent / "static"

AVATAR_PALETTE = [
    "#0284c7",
    "#7c3aed",
    "#059669",
    "#d97706",
    "#e11d48",
    "#0d9488",
]

# Typed aiohttp AppKeys (avoids aiohttp 3.9+ NotAppKeyWarning)
KEY_OPTIONS: web.AppKey[dict[str, Any]] = web.AppKey("options", dict)
KEY_STORE: web.AppKey[SpeedianceStore] = web.AppKey("store", SpeedianceStore)
KEY_PROFILES: web.AppKey[dict[str, dict[str, Any]]] = web.AppKey("profiles", dict)
KEY_MCP: web.AppKey[SpeedianceMCPHandler] = web.AppKey("mcp", SpeedianceMCPHandler)
KEY_HTTP_SESSION: web.AppKey[ClientSession] = web.AppKey("http_session", ClientSession)


def _slugify(value: str, fallback: str = "user") -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return slug or fallback


def load_addon_options() -> dict[str, Any]:
    """Load HA Add-on options from /data/options.json or environment overrides."""
    opts: dict[str, Any] = {
        "email": os.environ.get("SPEEDIANCE_EMAIL", ""),
        "password": os.environ.get("SPEEDIANCE_PASSWORD", ""),
        "region": os.environ.get("SPEEDIANCE_REGION", "Global"),
        "unit": os.environ.get("SPEEDIANCE_UNIT", "kg"),
        "device_model": os.environ.get("SPEEDIANCE_DEVICE_MODEL", "gym_monster_3"),
        "device_type": int(os.environ.get("SPEEDIANCE_DEVICE_TYPE", "1")),
        "client_type": os.environ.get("SPEEDIANCE_CLIENT_TYPE", "nano"),
        "timezone": os.environ.get("TZ", "Australia/Sydney"),
        "enable_mcp": os.environ.get("SPEEDIANCE_ENABLE_MCP", "true").lower() == "true",
        "api_token": os.environ.get("SPEEDIANCE_API_TOKEN", ""),
        "users": [],
    }
    options_file = os.environ.get("SPEEDIANCE_OPTIONS_FILE", "/data/options.json")
    if os.path.exists(options_file):
        try:
            loaded = json.loads(Path(options_file).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if v is not None and v != "":
                        opts[k] = v
        except Exception as err:
            _LOGGER.warning("Failed reading %s: %s", options_file, err)
    return opts


def _resolve_profile(app: web.Application, requested: str | None) -> tuple[str, dict[str, Any]]:
    profiles = app[KEY_PROFILES]
    if not profiles:
        raise SpeedianceError("No user profiles configured")
    if requested:
        if requested in profiles:
            return requested, profiles[requested]
        # Allow matching by display name (case-insensitive)
        req_low = requested.strip().lower()
        for pid, entry in profiles.items():
            if str(entry.get("name", "")).strip().lower() == req_low:
                return pid, entry
        raise SpeedianceError(f"Unknown user profile: {requested}")
    first_id = next(iter(profiles))
    return first_id, profiles[first_id]


def _get_req_profile(request: web.Request) -> tuple[str, str, SpeedianceClient]:
    req_user = request.query.get("user") or request.headers.get("X-Speediance-User")
    pid, entry = _resolve_profile(request.app, req_user)
    return pid, str(entry["name"]), entry["client"]


def _serialize_profiles(app: web.Application) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pid, entry in app[KEY_PROFILES].items():
        c: SpeedianceClient = entry["client"]
        out.append(
            {
                "id": pid,
                "name": entry["name"],
                "avatar_color": entry.get("avatar_color", AVATAR_PALETTE[0]),
                "authenticated": c.is_authenticated,
                "email": c.email,
                "user_id": c.user_id,
                "region": c.region,
                "unit": c.unit,
                "device_model": c.device_model,
                "device_type": c.device_type,
                "client_type": c.client_type,
                "timezone": c.timezone_name,
            }
        )
    return out


def _check_api_token(request: web.Request) -> bool:
    expected = request.app[KEY_OPTIONS].get("api_token", "")
    if not expected:
        return True
    if request.headers.get("X-Ingress-Path"):
        return True
    auth = request.headers.get("Authorization", "")
    if auth == f"Bearer {expected}":
        return True
    if request.query.get("token") == expected:
        return True
    return False


@web.middleware
async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    if request.path.startswith("/api/") or request.path == "/mcp":
        if not _check_api_token(request):
            return web.json_response({"error": "Invalid or missing API token"}, status=401)
    try:
        return await handler(request)
    except SpeedianceAuthError as err:
        return web.json_response({"error": str(err), "auth_required": True}, status=401)
    except SpeedianceError as err:
        return web.json_response({"error": str(err)}, status=502)


async def handle_index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


# ── Multi-User Profile Routes ─────────────────────────────────────────────────


async def handle_users_list(request: web.Request) -> web.Response:
    return web.json_response({"users": _serialize_profiles(request.app)})


async def handle_users_create(request: web.Request) -> web.Response:
    body = await request.json()
    name = str(body.get("name") or "").strip()
    email = str(body.get("email") or "").strip()
    password = str(body.get("password") or "")
    if not name:
        return web.json_response({"error": "Display name is required"}, status=400)

    opts = request.app[KEY_OPTIONS]
    profiles = request.app[KEY_PROFILES]
    store = request.app[KEY_STORE]

    base_id = _slugify(name, "user")
    pid = base_id
    suffix = 2
    while pid in profiles:
        pid = f"{base_id}_{suffix}"
        suffix += 1

    color = str(body.get("avatar_color") or AVATAR_PALETTE[len(profiles) % len(AVATAR_PALETTE)])
    http_session = request.app.get(KEY_HTTP_SESSION)
    if http_session is None:
        http_session = ClientSession()
        request.app[KEY_HTTP_SESSION] = http_session

    client = SpeedianceClient(
        http_session,
        email=email,
        password=password,
        region=str(body.get("region") or opts.get("region", "Global")),
        unit=str(body.get("unit") or opts.get("unit", "kg")),
        device_model=str(body.get("device_model") or opts.get("device_model", "gym_monster_3")),
        device_type=int(body.get("device_type") or opts.get("device_type", 1)),
        client_type=str(body.get("client_type") or opts.get("client_type", "nano")),
        timezone_name=str(body.get("timezone") or opts.get("timezone", "Australia/Sydney")),
    )

    if email and password:
        await client.login(email, password)

    profiles[pid] = {"id": pid, "name": name, "avatar_color": color, "client": client}
    store.upsert_profile(
        pid,
        {
            "name": name,
            "avatar_color": color,
            "email": client.email,
            "password": client.password if body.get("remember", True) else "",
            "user_id": client.user_id,
            "token": client.token,
            "region": client.region,
            "unit": client.unit,
            "device_model": client.device_model,
            "device_type": client.device_type,
            "client_type": client.client_type,
            "timezone": client.timezone_name,
        },
    )
    return web.json_response(
        {"created": True, "profile": next(u for u in _serialize_profiles(request.app) if u["id"] == pid)},
        status=201,
    )


async def handle_users_delete(request: web.Request) -> web.Response:
    pid = request.match_info["profile_id"]
    profiles = request.app[KEY_PROFILES]
    if pid not in profiles:
        return web.json_response({"error": "Profile not found"}, status=404)
    if len(profiles) <= 1:
        return web.json_response({"error": "Cannot delete the last remaining user profile"}, status=400)
    profiles.pop(pid, None)
    request.app[KEY_STORE].delete_profile(pid)
    return web.json_response({"deleted": pid})


# ── Status, Auth & Settings ───────────────────────────────────────────────────


async def handle_status(request: web.Request) -> web.Response:
    pid, name, client = _get_req_profile(request)
    store = request.app[KEY_STORE]
    opts = request.app[KEY_OPTIONS]
    return web.json_response(
        {
            "profile_id": pid,
            "profile_name": name,
            "authenticated": client.is_authenticated,
            "email": client.email,
            "user_id": client.user_id,
            "region": client.region,
            "unit": client.unit,
            "device_model": client.device_model,
            "device_type": client.device_type,
            "client_type": client.client_type,
            "timezone": client.timezone_name,
            "mcp_enabled": bool(opts.get("enable_mcp", True)),
            "library_count": store.get_library_count(client.device_type),
            "library_updated_at": store.get_library_updated_at(client.device_type),
            "last_debug": client.last_debug_info,
            "users": _serialize_profiles(request.app),
        }
    )


async def handle_login(request: web.Request) -> web.Response:
    pid, name, client = _get_req_profile(request)
    body = await request.json()
    store = request.app[KEY_STORE]

    if body.get("name"):
        request.app[KEY_PROFILES][pid]["name"] = str(body["name"]).strip()
        name = request.app[KEY_PROFILES][pid]["name"]
    if body.get("region"):
        client.region = str(body["region"])
    if body.get("unit"):
        client.unit = str(body["unit"])
    if body.get("device_model"):
        client.device_model = str(body["device_model"])
    if body.get("device_type"):
        client.device_type = int(body["device_type"])
    if body.get("client_type"):
        client.client_type = str(body["client_type"])
    if body.get("timezone"):
        client.timezone_name = str(body["timezone"])

    email = str(body.get("email") or client.email).strip()
    password = str(body.get("password") or client.password)
    auth = await client.login(email, password)

    store.upsert_profile(
        pid,
        {
            "name": name,
            "avatar_color": request.app[KEY_PROFILES][pid].get("avatar_color", AVATAR_PALETTE[0]),
            "email": client.email,
            "password": client.password if body.get("remember", True) else "",
            "user_id": auth["user_id"],
            "token": auth["token"],
            "region": client.region,
            "unit": client.unit,
            "device_model": client.device_model,
            "device_type": client.device_type,
            "client_type": client.client_type,
            "timezone": client.timezone_name,
        },
    )
    return web.json_response(
        {
            "profile_id": pid,
            "authenticated": True,
            "user_id": auth["user_id"],
            "client_type": client.client_type,
        }
    )


async def handle_logout(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    await client.logout()
    request.app[KEY_STORE].clear_session_tokens(profile_id=pid)
    return web.json_response({"profile_id": pid, "authenticated": False})


async def handle_settings(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    body = await request.json()
    store = request.app[KEY_STORE]

    if body.get("name"):
        request.app[KEY_PROFILES][pid]["name"] = str(body["name"]).strip()
    if body.get("avatar_color"):
        request.app[KEY_PROFILES][pid]["avatar_color"] = str(body["avatar_color"])
    for field in ("region", "unit", "device_model", "client_type", "timezone"):
        if field in body and body[field]:
            setattr(client, "timezone_name" if field == "timezone" else field, str(body[field]))
    if "device_type" in body and body["device_type"] is not None:
        client.device_type = int(body["device_type"])

    store.upsert_profile(
        pid,
        {
            "name": request.app[KEY_PROFILES][pid]["name"],
            "avatar_color": request.app[KEY_PROFILES][pid].get("avatar_color", AVATAR_PALETTE[0]),
            "region": client.region,
            "unit": client.unit,
            "device_model": client.device_model,
            "device_type": client.device_type,
            "client_type": client.client_type,
            "timezone": client.timezone_name,
        },
    )
    return web.json_response({"updated": True, "profile_id": pid, "device_type": client.device_type, "unit": client.unit})


async def handle_probe_devices(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    results = await client.probe_device_types([1, 2, 3, 4, 5])
    return web.json_response({"probes": results})


# ── Unified Gym Display Overview & HA Snapshot ────────────────────────────────


async def _build_user_snapshot(
    pid: str,
    name: str,
    client: SpeedianceClient,
    store: SpeedianceStore,
    *,
    month: str | None = None,
) -> dict[str, Any]:
    today = date.today()
    start_90 = (today - timedelta(days=90)).isoformat()
    end = today.isoformat()
    target_month = month or today.strftime("%Y-%m")
    next_m = ((today.replace(day=28) + timedelta(days=4)).replace(day=1)).strftime("%Y-%m")

    records = await client.get_training_records(start_90, end)
    workouts = await client.get_user_workouts()
    cal_target = await client.get_calendar_month(target_month)
    cal_extra = await client.get_calendar_month(next_m) if target_month == today.strftime("%Y-%m") else []
    fatigue = await client.get_muscle_fatigue()
    profile = await client.get_profile()
    recovery = await client.get_recovery(end)
    sleep = await client.get_sleep(end)
    health_score = await client.get_health_score()

    snapshot = compute_snapshot(
        records=records,
        workouts=workouts,
        calendar_raw=[*cal_target, *cal_extra],
        muscle_fatigue=fatigue,
        profile=profile,
        recovery=recovery,
        sleep=sleep,
        health_score=health_score,
        today=today,
    )
    snapshot["profile_id"] = pid
    snapshot["profile_name"] = name
    snapshot["unit"] = client.unit
    snapshot["device_model"] = client.device_model
    snapshot["personal_bests"] = store.get_personal_bests(12, profile_id=pid)
    snapshot["calendar_month"] = target_month
    snapshot["calendar_days"] = cal_target
    return snapshot


async def handle_snapshot(request: web.Request) -> web.Response:
    pid, name, client = _get_req_profile(request)
    snap = await _build_user_snapshot(pid, name, client, request.app[KEY_STORE])
    return web.json_response(snap)


async def handle_display_overview(request: web.Request) -> web.Response:
    """Single-call payload for the Wall Display Dashboard (user list + general stats + calendar)."""
    pid, name, client = _get_req_profile(request)
    month = request.query.get("month") or date.today().strftime("%Y-%m")
    users = _serialize_profiles(request.app)
    if not client.is_authenticated:
        return web.json_response(
            {
                "active_user": pid,
                "active_user_name": name,
                "authenticated": False,
                "users": users,
                "calendar_month": month,
                "snapshot": None,
            }
        )
    snap = await _build_user_snapshot(pid, name, client, request.app[KEY_STORE], month=month)
    return web.json_response(
        {
            "active_user": pid,
            "active_user_name": name,
            "authenticated": True,
            "users": users,
            "calendar_month": month,
            "snapshot": snap,
        }
    )


# ── Workouts, Exercises, Calendar, History & Exports ──────────────────────────


async def handle_workouts_list(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    workouts = await client.get_user_workouts()
    return web.json_response({"profile_id": pid, "unit": client.unit, "workouts": workouts})


async def handle_workout_detail(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    code = request.match_info["code"]
    detail = await client.get_workout_detail(code)
    return web.json_response({"workout": detail})


async def handle_workout_create(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    body = await request.json()
    res = await client.save_workout(body["name"], body["exercises"])
    return web.json_response({"status": "created", "workout": res}, status=201)


async def handle_workout_update(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    template_id = int(request.match_info["template_id"])
    body = await request.json()
    res = await client.save_workout(body["name"], body["exercises"], template_id=template_id)
    return web.json_response({"status": "updated", "workout": res})


async def handle_workout_delete(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    template_id = int(request.match_info["template_id"])
    await client.delete_workout(template_id)
    return web.json_response({"status": "deleted", "template_id": template_id})


async def handle_exercises_search(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    store = request.app[KEY_STORE]
    if store.get_library_count(client.device_type) == 0 and client.is_authenticated:
        fetched = await client.fetch_full_library()
        store.save_library(client.device_type, fetched)

    q = request.query.get("q", "")
    category = request.query.get("category", "")
    fav_only = request.query.get("favorites", "").lower() == "true"
    hide_avoided = request.query.get("hide_avoided", "").lower() == "true"
    limit = int(request.query.get("limit", "120"))

    exercises = store.search_library(
        client.device_type,
        profile_id=pid,
        query=q,
        category=category,
        favorites_only=fav_only,
        hide_avoided=hide_avoided,
        limit=limit,
    )
    categories = store.get_library_categories(client.device_type)
    return web.json_response(
        {
            "profile_id": pid,
            "count": len(exercises),
            "total_cached": store.get_library_count(client.device_type),
            "categories": categories,
            "exercises": exercises,
        }
    )


async def handle_exercises_refresh(request: web.Request) -> web.Response:
    _, _, client = _get_req_profile(request)
    store = request.app[KEY_STORE]
    fetched = await client.fetch_full_library()
    saved_count = store.save_library(client.device_type, fetched)
    return web.json_response({"refreshed": True, "count": saved_count})


async def handle_exercise_mark(request: web.Request) -> web.Response:
    pid, _, _ = _get_req_profile(request)
    store = request.app[KEY_STORE]
    ex_id = int(request.match_info["exercise_id"])
    body = await request.json()
    mark = store.set_exercise_mark(
        ex_id,
        profile_id=pid,
        favorite=body.get("favorite"),
        avoided=body.get("avoided"),
        avoid_reason=body.get("avoid_reason"),
        note=body.get("note"),
    )
    return web.json_response({"mark": mark})


async def handle_calendar_get(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    month = request.query.get("month") or date.today().strftime("%Y-%m")
    days = await client.get_calendar_month(month)
    return web.json_response({"profile_id": pid, "month": month, "days": days})


async def handle_calendar_schedule(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    body = await request.json()
    await client.schedule_workout(
        str(body["date"]),
        str(body["template_code"]),
        schedule=bool(body.get("schedule", True)),
    )
    return web.json_response(
        {
            "profile_id": pid,
            "date": body["date"],
            "template_code": body["template_code"],
            "scheduled": bool(body.get("schedule", True)),
        }
    )


async def handle_history_list(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    days = int(request.query.get("days", "90"))
    end_str = request.query.get("end_date") or date.today().isoformat()
    start_str = request.query.get("start_date") or (
        date.fromisoformat(end_str) - timedelta(days=days)
    ).isoformat()
    sessions = await client.get_training_records(start_str, end_str)
    return web.json_response(
        {
            "profile_id": pid,
            "start_date": start_str,
            "end_date": end_str,
            "unit": client.unit,
            "sessions": sessions,
        }
    )


async def handle_history_detail(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    store = request.app[KEY_STORE]
    training_id = request.match_info["training_id"]
    ttype = request.query.get("training_type", "custom")
    session_date = request.query.get("date") or date.today().isoformat()

    raw = await client.get_training_detail(training_id, ttype)
    normalized = normalize_session_detail(raw)
    if normalized:
        store.record_session_prs(session_date, normalized, profile_id=pid)
    return web.json_response(
        {
            "profile_id": pid,
            "training_id": training_id,
            "training_type": ttype,
            "unit": client.unit,
            "exercises": normalized,
        }
    )


async def handle_export_csv(request: web.Request) -> web.Response:
    pid, _, client = _get_req_profile(request)
    days = int(request.query.get("days", "365"))
    end_str = date.today().isoformat()
    start_str = (date.today() - timedelta(days=days)).isoformat()
    records = await client.get_training_records(start_str, end_str)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["date", "title", "training_id", f"volume_{client.unit}", "calories_kcal", "duration_sec"])
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rdate = parse_record_date(rec)
        writer.writerow(
            [
                rdate.isoformat() if rdate else "",
                rec.get("title") or rec.get("name") or rec.get("templateName") or "Session",
                rec.get("id") or rec.get("trainingId") or "",
                rec.get("totalCapacity") or rec.get("capacity") or 0,
                rec.get("calorie") or rec.get("calories") or 0,
                rec.get("duration") or rec.get("trainingTime") or 0,
            ]
        )
    return web.Response(
        text=buf.getvalue(),
        content_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="speediance_{pid}_{end_str}.csv"'},
    )


async def handle_calendar_ics(request: web.Request) -> web.Response:
    pid, name, client = _get_req_profile(request)
    today = date.today()
    this_m = today.strftime("%Y-%m")
    next_m = ((today.replace(day=28) + timedelta(days=4)).replace(day=1)).strftime("%Y-%m")
    raw_days = [
        *(await client.get_calendar_month(this_m)),
        *(await client.get_calendar_month(next_m)),
    ]

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Speediance HA Manager//EN",
        f"X-WR-CALNAME:Speediance Workouts ({name})",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for day_entry in raw_days:
        if not isinstance(day_entry, dict):
            continue
        day_str = str(day_entry.get("date") or day_entry.get("day") or day_entry.get("thatDay") or "")[:10]
        if not day_str:
            continue
        try:
            d_obj = date.fromisoformat(day_str)
        except ValueError:
            continue
        for key in ("templateReservationList", "reservationList", "planList"):
            for entry in day_entry.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                title = str(entry.get("templateName") or entry.get("name") or "Speediance Workout")
                code = str(entry.get("templateCode") or entry.get("code") or "workout")
                dt_start = d_obj.strftime("%Y%m%d")
                dt_end = (d_obj + timedelta(days=1)).strftime("%Y%m%d")
                lines.extend(
                    [
                        "BEGIN:VEVENT",
                        f"UID:speediance-{pid}-{dt_start}-{code}@homeassistant.local",
                        f"DTSTAMP:{stamp}",
                        f"DTSTART;VALUE=DATE:{dt_start}",
                        f"DTEND;VALUE=DATE:{dt_end}",
                        f"SUMMARY:{title}",
                        f"DESCRIPTION:Speediance planned workout ({name}, code: {code})",
                        "END:VEVENT",
                    ]
                )
    lines.append("END:VCALENDAR")
    return web.Response(text="\r\n".join(lines) + "\r\n", content_type="text/calendar")


async def handle_mcp(request: web.Request) -> web.Response:
    if not request.app[KEY_OPTIONS].get("enable_mcp", True):
        return web.json_response({"error": "MCP server is disabled in add-on options"}, status=403)
    mcp = request.app[KEY_MCP]
    payload = await request.json()
    default_user = request.query.get("user") or request.headers.get("X-Speediance-User")
    response = await mcp.handle_jsonrpc(payload, default_user=default_user)
    return web.json_response(response)


async def on_startup(app: web.Application) -> None:
    http_session = ClientSession()
    app[KEY_HTTP_SESSION] = http_session
    opts = app[KEY_OPTIONS]
    store = app[KEY_STORE]
    profiles = app[KEY_PROFILES]

    saved_profiles = store.load_profiles()

    # 1. Load any persisted profiles from disk
    for idx, (pid, data) in enumerate(saved_profiles.items()):
        profiles[pid] = {
            "id": pid,
            "name": data.get("name") or pid.title(),
            "avatar_color": data.get("avatar_color") or AVATAR_PALETTE[idx % len(AVATAR_PALETTE)],
            "client": SpeedianceClient(
                http_session,
                email=data.get("email", ""),
                password=data.get("password", ""),
                region=data.get("region") or opts.get("region", "Global"),
                unit=data.get("unit") or opts.get("unit", "kg"),
                device_model=data.get("device_model") or opts.get("device_model", "gym_monster_3"),
                device_type=int(data.get("device_type") or opts.get("device_type", 1)),
                client_type=data.get("client_type") or opts.get("client_type", "nano"),
                timezone_name=data.get("timezone") or opts.get("timezone", "Australia/Sydney"),
                user_id=data.get("user_id", ""),
                token=data.get("token", ""),
            ),
        }

    # 2. Merge multi-user `users:` list from HA Add-on options.json
    for idx, u in enumerate(opts.get("users") or []):
        if not isinstance(u, dict) or not u.get("name"):
            continue
        pid = _slugify(str(u["name"]), f"user_{idx + 1}")
        saved_u = saved_profiles.get(pid, {})
        profiles[pid] = {
            "id": pid,
            "name": str(u["name"]),
            "avatar_color": str(u.get("avatar_color") or saved_u.get("avatar_color") or AVATAR_PALETTE[len(profiles) % len(AVATAR_PALETTE)]),
            "client": SpeedianceClient(
                http_session,
                email=str(u.get("email") or saved_u.get("email", "")),
                password=str(u.get("password") or saved_u.get("password", "")),
                region=str(u.get("region") or opts.get("region", "Global")),
                unit=str(u.get("unit") or opts.get("unit", "kg")),
                device_model=str(u.get("device_model") or opts.get("device_model", "gym_monster_3")),
                device_type=int(u.get("device_type") or opts.get("device_type", 1)),
                client_type=str(u.get("client_type") or opts.get("client_type", "nano")),
                timezone_name=str(opts.get("timezone", "Australia/Sydney")),
                user_id=saved_u.get("user_id", ""),
                token=saved_u.get("token", ""),
            ),
        }

    # 3. Ensure at least one default profile exists (single-user options fallback)
    if not profiles:
        profiles["default"] = {
            "id": "default",
            "name": "Primary User",
            "avatar_color": AVATAR_PALETTE[0],
            "client": SpeedianceClient(
                http_session,
                email=str(opts.get("email", "")),
                password=str(opts.get("password", "")),
                region=str(opts.get("region", "Global")),
                unit=str(opts.get("unit", "kg")),
                device_model=str(opts.get("device_model", "gym_monster_3")),
                device_type=int(opts.get("device_type", 1)),
                client_type=str(opts.get("client_type", "nano")),
                timezone_name=str(opts.get("timezone", "Australia/Sydney")),
            ),
        }

    # Auto-login profiles that have credentials configured
    for pid, entry in profiles.items():
        c: SpeedianceClient = entry["client"]
        if c.email and c.password and not c.is_authenticated:
            try:
                auth = await c.login()
                store.upsert_profile(
                    pid,
                    {
                        "name": entry["name"],
                        "avatar_color": entry["avatar_color"],
                        "email": c.email,
                        "user_id": auth["user_id"],
                        "token": auth["token"],
                    },
                )
                _LOGGER.info("Signed in profile '%s' (%s, slot=%s)", entry["name"], c.region, c.client_type)
            except SpeedianceError as err:
                _LOGGER.warning("Startup login failed for profile '%s': %s", entry["name"], err)


async def on_cleanup(app: web.Application) -> None:
    http_session = app.get(KEY_HTTP_SESSION)
    if http_session is not None:
        await http_session.close()


def create_app(
    *,
    data_dir: str | Path | None = None,
    options: dict[str, Any] | None = None,
    client_override: SpeedianceClient | None = None,
    profiles_override: dict[str, dict[str, Any]] | None = None,
) -> web.Application:
    app = web.Application(middlewares=[auth_middleware])
    app[KEY_OPTIONS] = options if options is not None else load_addon_options()
    resolved_dir = data_dir or os.environ.get("SPEEDIANCE_DATA_DIR") or "/tmp/speediance_manager_data"
    app[KEY_STORE] = SpeedianceStore(resolved_dir)
    app[KEY_PROFILES] = {}

    if profiles_override is not None:
        app[KEY_PROFILES].update(profiles_override)
    elif client_override is not None:
        app[KEY_PROFILES]["default"] = {
            "id": "default",
            "name": "Primary User",
            "avatar_color": AVATAR_PALETTE[0],
            "client": client_override,
        }
    else:
        app.on_startup.append(on_startup)
        app.on_cleanup.append(on_cleanup)

    def _resolve_mcp_client(req_user: str | None) -> tuple[str, SpeedianceClient]:
        pid, entry = _resolve_profile(app, req_user)
        return pid, entry["client"]

    app[KEY_MCP] = SpeedianceMCPHandler(
        _resolve_mcp_client,
        lambda: _serialize_profiles(app),
        app[KEY_STORE],
    )

    app.router.add_get("/", handle_index)
    app.router.add_static("/static", STATIC_DIR, show_index=False)
    app.router.add_get("/api/users", handle_users_list)
    app.router.add_post("/api/users", handle_users_create)
    app.router.add_delete("/api/users/{profile_id}", handle_users_delete)
    app.router.add_get("/api/display/overview", handle_display_overview)
    app.router.add_get("/api/status", handle_status)
    app.router.add_post("/api/login", handle_login)
    app.router.add_post("/api/logout", handle_logout)
    app.router.add_post("/api/settings", handle_settings)
    app.router.add_get("/api/probe-devices", handle_probe_devices)
    app.router.add_get("/api/ha/snapshot", handle_snapshot)
    app.router.add_get("/api/workouts", handle_workouts_list)
    app.router.add_get("/api/workouts/{code}", handle_workout_detail)
    app.router.add_post("/api/workouts", handle_workout_create)
    app.router.add_put("/api/workouts/{template_id}", handle_workout_update)
    app.router.add_delete("/api/workouts/{template_id}", handle_workout_delete)
    app.router.add_get("/api/exercises", handle_exercises_search)
    app.router.add_post("/api/exercises/refresh", handle_exercises_refresh)
    app.router.add_post("/api/exercises/{exercise_id}/mark", handle_exercise_mark)
    app.router.add_get("/api/calendar", handle_calendar_get)
    app.router.add_post("/api/calendar/schedule", handle_calendar_schedule)
    app.router.add_get("/api/history", handle_history_list)
    app.router.add_get("/api/history/{training_id}", handle_history_detail)
    app.router.add_get("/api/export/history.csv", handle_export_csv)
    app.router.add_get("/api/calendar.ics", handle_calendar_ics)
    app.router.add_post("/mcp", handle_mcp)
    return app


def main() -> None:
    port = int(os.environ.get("PORT", "8099"))
    _LOGGER.info("Starting Speediance Gym Manager Add-on on 0.0.0.0:%s", port)
    web.run_app(create_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
