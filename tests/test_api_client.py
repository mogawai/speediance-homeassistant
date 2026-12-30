"""Unit tests for the async Speediance Cloud API client and telemetry normalization."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
from aiohttp import web
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.speediance.api import (
    SpeedianceApiClient,
    SpeedianceAuthError,
    format_timezone_headers,
    normalize_session_detail,
)


def test_format_timezone_headers_australia_sydney() -> None:
    headers = format_timezone_headers("Australia/Sydney")
    assert headers["Timezone"] == "Australia/Sydney"
    assert headers["Utc_offset"] in {"+1000", "+1100"}


def test_normalize_session_detail_dual_cable_and_ragged_arrays() -> None:
    raw = [
        {
            "groupId": 1001,
            "actionName": "Vita Pull",
            "completionMethod": 5,
            "dataStatType": 0,
            "maxWeightPr": 1,
            "forceControlScore": 92,
            "finishedReps": [
                {
                    "targetCount": 20,
                    "finishedCount": 13,
                    "time": 20,
                    "trainingInfoDetail": {
                        # Dual-cable: top-level weights has acceleration spikes (48.5)
                        "weights": [7.5, 48.5, 47.0, 12.0],
                        "leftWeights": [10.0, 10.0, 10.0],
                        "rightWeights": [10.0, 10.0, 10.0, 10.0],
                        # Ragged telemetry channels of differing lengths
                        "leftAmplitudes": [0.8, 0.82, 0.81],
                        "leftWatts": [180.0, 190.0],
                        "rightAmplitudes": [0.79, 0.80, 0.81, 0.80],
                        "rightWatts": [185.0, 195.0, 188.0],
                        "leftRopeSpeeds": [0.9, 1.0],
                    },
                },
                {
                    "targetCount": 20,
                    "finishedCount": 0,
                    "time": 0,
                    "trainingInfoDetail": {},
                },
            ],
        }
    ]
    out = normalize_session_detail(raw)
    assert len(out) == 1
    ex = out[0]
    assert ex["name"] == "Vita Pull"
    assert ex["pr_flags"]["max_weight"] is True
    assert ex["force_control_score"] == 92

    set1 = ex["sets"][0]
    assert set1["target_unit"] == "sec"
    assert set1["finished_reps"] == 13
    assert set1["skipped"] is False
    # True dual-cable resistance is 10 + 10 = 20.0 (NOT 48.5 spike!)
    assert set1["weight"] == 20.0
    assert set1["peak_weight"] == 20.0
    assert set1["avg_watts"] is not None
    assert set1["avg_rom_m"] is not None

    set2 = ex["sets"][1]
    assert set2["skipped"] is True


@pytest.mark.asyncio
async def test_login_slots_auto_relogin_and_save_workout_payloads() -> None:
    captured_requests: list[dict[str, Any]] = []
    token_counter = {"n": 0}

    async def verify_identity(request: web.Request) -> web.Response:
        captured_requests.append(
            {
                "path": request.path,
                "app_type": request.headers.get("App_type"),
                "version": request.headers.get("Versioncode"),
                "tz": request.headers.get("Timezone"),
                "body": await request.json(),
            }
        )
        return web.json_response({"code": 0, "data": {"isExist": True, "hasPwd": True}})

    async def by_pass(request: web.Request) -> web.Response:
        token_counter["n"] += 1
        captured_requests.append(
            {
                "path": request.path,
                "app_type": request.headers.get("App_type"),
                "version": request.headers.get("Versioncode"),
                "body": await request.json(),
            }
        )
        return web.json_response(
            {"code": 0, "data": {"token": f"tok-{token_counter['n']}", "appUserId": "99999"}}
        )

    async def batch_details(request: web.Request) -> web.Response:
        # Simulate token displacement (code 90) on first call to test auto-relogin on bike slot
        if request.headers.get("Token") == "tok-1":
            return web.json_response({"code": 90, "message": "offline"})
        return web.json_response(
            {
                "code": 0,
                "data": [
                    {
                        "id": 101,
                        "isLeftRight": 1,
                        "dataStatType": 0,
                        "actionLibraryList": [{"id": 5101}],
                    },
                    {
                        "id": 202,
                        "isLeftRight": 0,
                        "dataStatType": 6,
                        "actionLibraryList": [{"id": 5202}],
                    },
                    {
                        "id": 303,
                        "isLeftRight": 0,
                        "dataStatType": 0,
                        "actionLibraryList": [{"id": 5303}],
                    },
                ],
            }
        )

    async def save_template(request: web.Request) -> web.Response:
        body = await request.json()
        captured_requests.append(
            {
                "path": request.path,
                "version": request.headers.get("Versioncode"),
                "app_type": request.headers.get("App_type"),
                "body": body,
            }
        )
        return web.json_response({"code": 0, "data": {"id": 777, "code": "TPL-777"}})

    app = web.Application()
    app.router.add_post("/api/app/v2/login/verifyIdentity", verify_identity)
    app.router.add_post("/api/app/v2/login/byPass", by_pass)
    app.router.add_get("/api/app/actionLibraryGroup/list", batch_details)
    app.router.add_post("/api/app/v2/customTrainingTemplate", save_template)

    server = aiohttp.test_utils.TestServer(app)
    await server.start_server()
    try:
        async with aiohttp.ClientSession() as session:
            client = SpeedianceApiClient(
                session,
                email="athlete@example.com",
                password="secret",
                region="Global",
                unit="kg",
                device_type=1,
                client_type="bike",
                timezone_name="Australia/Sydney",
            )
            # Point base_url to local mock server
            client._request_orig = client._request  # type: ignore[attr-defined]
            base = str(server.make_url("")).rstrip("/")
            type(client).base_url = property(lambda self: base)  # type: ignore[assignment]

            auth = await client.login()
            assert auth["token"] == "tok-1"
            assert captured_requests[0]["app_type"] == "BIKE"
            assert captured_requests[0]["version"] == "1"
            assert captured_requests[0]["tz"] == "Australia/Sydney"

            res = await client.save_workout(
                "GM3 Australia Test",
                [
                    {
                        "group_id": 101,  # Unilateral -> should auto-expand 2 sets to 4 (1,2,1,2)
                        "sets": [
                            {"reps": 10, "weight": 20.0, "mode": 1, "rest": 60},
                            {"reps": 10, "weight": 22.5, "mode": 3, "rest": 90},
                        ],
                    },
                    {
                        "group_id": 202,  # Vita (dataStatType=6) -> unclamped levels 12,16; weights 0,0
                        "sets": [
                            {"reps": 30, "weight": 12, "unit": "sec", "rest": 45},
                            {"reps": 30, "weight": 16, "unit": "sec", "rest": 45},
                        ],
                    },
                    {
                        "group_id": 303,  # RM preset -> weights "3.5", counterweight "75"
                        "preset_id": 1,
                        "sets": [{"reps": 8, "weight": 75, "mode": 1, "rest": 60}],
                    },
                ],
            )
            assert res["code"] == "TPL-777"
            assert client.token == "tok-2"  # Auto re-logged in after code 90

            save_req = [r for r in captured_requests if r["path"] == "/api/app/v2/customTrainingTemplate"][-1]
            assert save_req["version"] == "41000"
            assert save_req["app_type"] == "SOFTWARE"
            actions = save_req["body"]["actionLibraryList"]

            # Unilateral auto-expanded
            assert actions[0]["leftRight"] == "1,2,1,2"
            assert actions[0]["weights"] == "20.0,20.0,22.5,22.5"
            assert actions[0]["sportMode"] == "1,1,3,3"

            # Vita level unclamped + timed completion
            assert actions[1]["level"] == "12,16"
            assert actions[1]["weights"] == "0,0"
            assert actions[1]["completionMethod"] == "2,2"

            # RM preset
            assert actions[2]["templatePresetId"] == 1
            assert actions[2]["weights"] == "3.5"
            assert actions[2]["counterweight2"] == "75"
    finally:
        await server.close()
        # Restore property
        SpeedianceApiClient.base_url = property(lambda self: f"https://{self.host}")  # type: ignore[assignment]
