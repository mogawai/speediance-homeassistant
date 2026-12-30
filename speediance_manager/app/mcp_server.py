"""Self-hosted Streamable HTTP MCP (Model Context Protocol) server for Speediance GM Manager.

Supports multi-user profiles: pass optional `user` (profile ID or name) to any tool
or target a specific user via `/mcp?user=<profile_id>`.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
from typing import Any, Callable

from .speediance_client import SpeedianceClient, SpeedianceError, compute_snapshot, normalize_session_detail
from .store import SpeedianceStore

MCP_PROTOCOL_VERSION = "2025-03-26"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_users",
        "description": "List all configured Speediance user profiles in this Home Assistant Add-on.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_training_summary",
        "description": "Get dashboard summary: streak, weekly/monthly volume & calories, last session, next scheduled workout, muscle fatigue peak, and recovery/sleep scores.",
        "inputSchema": {
            "type": "object",
            "properties": {"user": {"type": "string", "description": "Optional user profile ID"}},
        },
    },
    {
        "name": "list_workouts",
        "description": "List all custom workout templates saved on the user's Speediance account.",
        "inputSchema": {
            "type": "object",
            "properties": {"user": {"type": "string", "description": "Optional user profile ID"}},
        },
    },
    {
        "name": "get_workout_detail",
        "description": "Inspect the exercises, sets, reps, weights, and rest times of a custom workout by template code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "template_code": {"type": "string", "description": "Workout template code"},
            },
            "required": ["template_code"],
        },
    },
    {
        "name": "search_exercises",
        "description": "Search the Speediance exercise library by name, muscle group, or category. Returns exercise group_ids needed for create_workout.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "query": {"type": "string", "description": "Search term (e.g. 'bench press', 'row', 'squat')"},
                "category": {"type": "string", "description": "Optional category filter"},
                "hide_avoided": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "create_workout",
        "description": "Create a new custom workout on the user's Speediance account so it syncs straight to their Gym Monster. Weights MUST be in the user's account unit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "name": {"type": "string", "description": "Workout name"},
                "exercises": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "group_id": {"type": "integer"},
                            "preset_id": {"type": "integer", "default": -1},
                            "is_unilateral_expanded": {"type": "boolean", "default": False},
                            "sets": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "reps": {"type": "integer"},
                                        "weight": {"type": "number"},
                                        "level": {"type": "integer"},
                                        "mode": {"type": "integer", "default": 1},
                                        "rest": {"type": "integer", "default": 60},
                                        "unit": {"type": "string", "enum": ["reps", "sec"], "default": "reps"},
                                    },
                                    "required": ["reps", "weight"],
                                },
                            },
                        },
                        "required": ["group_id", "sets"],
                    },
                },
            },
            "required": ["name", "exercises"],
        },
    },
    {
        "name": "update_workout",
        "description": "Update an existing custom workout template by numeric template_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "template_id": {"type": "integer"},
                "name": {"type": "string"},
                "exercises": {"type": "array"},
            },
            "required": ["template_id", "name", "exercises"],
        },
    },
    {
        "name": "delete_workout",
        "description": "Delete a custom workout template by numeric template_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "template_id": {"type": "integer"},
            },
            "required": ["template_id"],
        },
    },
    {
        "name": "get_calendar",
        "description": "Get scheduled and completed workouts for a calendar month (YYYY-MM).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "month": {"type": "string", "description": "YYYY-MM (defaults to current month)"},
            },
        },
    },
    {
        "name": "schedule_workout",
        "description": "Schedule or unschedule a custom workout template on a date (YYYY-MM-DD).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD (today or future)"},
                "template_code": {"type": "string"},
                "schedule": {"type": "boolean", "default": True},
            },
            "required": ["date", "template_code"],
        },
    },
    {
        "name": "get_history",
        "description": "Get completed training sessions over a date window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "days": {"type": "integer", "default": 30, "minimum": 1, "maximum": 365},
                "start_date": {"type": "string"},
                "end_date": {"type": "string"},
            },
        },
    },
    {
        "name": "get_session_detail",
        "description": "Get per-set resistance, reps, watts, speed, and range of motion for a completed session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "training_id": {"type": "string"},
                "training_type": {
                    "type": "string",
                    "enum": ["custom", "course", "ai", "free", "free_detail", "manual"],
                    "default": "custom",
                },
            },
            "required": ["training_id"],
        },
    },
    {
        "name": "get_muscle_fatigue",
        "description": "Get per-body-part muscle fatigue & load status from Speediance.",
        "inputSchema": {
            "type": "object",
            "properties": {"user": {"type": "string"}},
        },
    },
    {
        "name": "get_recovery",
        "description": "Get overnight recovery, HRV, and sleep data for a date (defaults to today).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
            },
        },
    },
    {
        "name": "get_personal_bests",
        "description": "Get cached all-time per-exercise personal best weights and session volumes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
]


class SpeedianceMCPHandler:
    """JSON-RPC 2.0 MCP tool dispatcher with multi-user profile support."""

    def __init__(
        self,
        resolve_client: Callable[[str | None], tuple[str, SpeedianceClient]],
        list_profiles: Callable[[], list[dict[str, Any]]],
        store: SpeedianceStore,
    ) -> None:
        self._resolve_client = resolve_client
        self._list_profiles = list_profiles
        self.store = store

    async def handle_jsonrpc(
        self, payload: dict[str, Any], *, default_user: str | None = None
    ) -> dict[str, Any]:
        req_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "speediance-ha-manager", "version": "1.1.0"},
                },
            }

        if method in ("notifications/initialized", "ping"):
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            try:
                output = await self._call_tool(
                    tool_name, args, requested_user=args.get("user") or default_user
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(output, indent=2, default=str)}],
                        "isError": False,
                    },
                }
            except (SpeedianceError, KeyError, ValueError) as err:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {err}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def _call_tool(
        self, name: str, args: dict[str, Any], *, requested_user: str | None = None
    ) -> Any:
        if name == "list_users":
            return {"users": self._list_profiles()}

        profile_id, client = self._resolve_client(requested_user)

        if name == "get_training_summary":
            today = date.today()
            start = (today - timedelta(days=90)).isoformat()
            end = today.isoformat()
            this_m = today.strftime("%Y-%m")
            next_m = ((today.replace(day=28) + timedelta(days=4)).replace(day=1)).strftime("%Y-%m")
            summary = compute_snapshot(
                records=await client.get_training_records(start, end),
                workouts=await client.get_user_workouts(),
                calendar_raw=[
                    *(await client.get_calendar_month(this_m)),
                    *(await client.get_calendar_month(next_m)),
                ],
                muscle_fatigue=await client.get_muscle_fatigue(),
                profile=await client.get_profile(),
                recovery=await client.get_recovery(end),
                sleep=await client.get_sleep(end),
                health_score=await client.get_health_score(),
                today=today,
            )
            summary["profile_id"] = profile_id
            summary["account_unit"] = client.unit
            summary["device_model"] = client.device_model
            return summary

        if name == "list_workouts":
            workouts = await client.get_user_workouts()
            return {"profile_id": profile_id, "unit": client.unit, "count": len(workouts), "workouts": workouts}

        if name == "get_workout_detail":
            return await client.get_workout_detail(str(args["template_code"]))

        if name == "search_exercises":
            if self.store.get_library_count(client.device_type) == 0 and client.is_authenticated:
                exercises = await client.fetch_full_library()
                self.store.save_library(client.device_type, exercises)
            results = self.store.search_library(
                client.device_type,
                profile_id=profile_id,
                query=str(args.get("query") or ""),
                category=str(args.get("category") or ""),
                hide_avoided=bool(args.get("hide_avoided", True)),
                limit=int(args.get("limit") or 20),
            )
            return {"profile_id": profile_id, "unit": client.unit, "count": len(results), "exercises": results}

        if name == "create_workout":
            return await client.save_workout(args["name"], args["exercises"])

        if name == "update_workout":
            return await client.save_workout(
                args["name"], args["exercises"], template_id=int(args["template_id"])
            )

        if name == "delete_workout":
            await client.delete_workout(int(args["template_id"]))
            return {"deleted": int(args["template_id"])}

        if name == "get_calendar":
            month = str(args.get("month") or date.today().strftime("%Y-%m"))
            return {"profile_id": profile_id, "month": month, "days": await client.get_calendar_month(month)}

        if name == "schedule_workout":
            await client.schedule_workout(
                str(args["date"]),
                str(args["template_code"]),
                schedule=bool(args.get("schedule", True)),
            )
            return {
                "profile_id": profile_id,
                "date": args["date"],
                "template_code": args["template_code"],
                "scheduled": bool(args.get("schedule", True)),
            }

        if name == "get_history":
            days = int(args.get("days") or 30)
            end_str = str(args.get("end_date") or date.today().isoformat())
            start_str = str(
                args.get("start_date")
                or (date.fromisoformat(end_str) - timedelta(days=days)).isoformat()
            )
            sessions = await client.get_training_records(start_str, end_str)
            return {"profile_id": profile_id, "start_date": start_str, "end_date": end_str, "count": len(sessions), "sessions": sessions}

        if name == "get_session_detail":
            raw = await client.get_training_detail(
                args["training_id"], str(args.get("training_type") or "custom")
            )
            return {"profile_id": profile_id, "training_id": args["training_id"], "exercises": normalize_session_detail(raw)}

        if name == "get_muscle_fatigue":
            return {"profile_id": profile_id, "muscle_fatigue": await client.get_muscle_fatigue()}

        if name == "get_recovery":
            day = str(args.get("date") or date.today().isoformat())
            return {
                "profile_id": profile_id,
                "date": day,
                "recovery": await client.get_recovery(day),
                "sleep": await client.get_sleep(day),
                "health_score": await client.get_health_score(),
            }

        if name == "get_personal_bests":
            return {
                "profile_id": profile_id,
                "unit": client.unit,
                "personal_bests": self.store.get_personal_bests(
                    int(args.get("limit") or 20), profile_id=profile_id
                ),
            }

        raise ValueError(f"Unknown MCP tool: {name}")
