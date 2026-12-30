"""End-to-end tests for the multi-user Speediance Gym Manager HA Add-on & Gym Display API."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from aiohttp.test_utils import TestClient, TestServer
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "speediance_manager"))

from app.main import create_app


class FakeSpeedianceClient:
    """In-memory fake Speediance client for fast deterministic Add-on tests."""

    def __init__(
        self,
        *,
        email: str = "gym3@example.com",
        user_id: str = "4242",
        workout_name: str = "GM3 Upper Push",
        session_volume: float = 3600.0,
        peak_muscle: str = "Chest",
    ) -> None:
        self.email = email
        self.user_id = user_id
        self.token = f"tok-{user_id}"
        self.region = "Global"
        self.unit = "kg"
        self.device_model = "gym_monster_3"
        self.device_type = 1
        self.client_type = "nano"
        self.timezone_name = "Australia/Sydney"
        self.last_debug_info: dict[str, Any] = {"status": 200}
        self._session_volume = session_volume
        self._peak_muscle = peak_muscle
        self.workouts: list[dict[str, Any]] = [
            {
                "id": 100,
                "code": "PUSH_A",
                "name": workout_name,
                "actionNum": 4,
                "totalCapacity": session_volume,
            }
        ]
        self.scheduled: list[dict[str, Any]] = [
            {
                "date": "2026-12-31",
                "templateReservationList": [
                    {"templateCode": "PUSH_A", "templateName": workout_name, "isFinish": 0}
                ],
            }
        ]

    @property
    def is_authenticated(self) -> bool:
        return bool(self.token)

    async def login(self, email: str | None = None, password: str | None = None) -> dict[str, Any]:
        self.token = f"tok-{self.user_id}"
        return {"user_id": self.user_id, "token": self.token}

    async def logout(self) -> None:
        self.token = ""

    async def get_profile(self) -> dict[str, Any]:
        return {"nickName": self.email.split("@")[0], "weight": 80.0, "unit": 0}

    async def probe_device_types(self, candidates: list[int] | None = None) -> list[dict[str, Any]]:
        return [{"device_type": 1, "category_count": 12, "workout_count": len(self.workouts)}]

    async def fetch_full_library(self) -> list[dict[str, Any]]:
        return [
            {
                "id": 501,
                "title": "Flat Bench Press",
                "category_name": "Chest",
                "muscle_group": "Pectorals",
                "isLeftRight": 0,
                "dataStatType": 0,
                "recommendedWeight": 25.0,
            },
            {
                "id": 502,
                "title": "Single Arm Cable Row",
                "category_name": "Back",
                "muscle_group": "Lats",
                "isLeftRight": 1,
                "dataStatType": 0,
                "recommendedWeight": 15.0,
            },
        ]

    async def get_user_workouts(self) -> list[dict[str, Any]]:
        return list(self.workouts)

    async def get_workout_detail(self, code: str) -> dict[str, Any] | None:
        return {
            "id": 100,
            "code": code,
            "name": self.workouts[0]["name"],
            "actionLibraryList": [],
        }

    async def save_workout(
        self, name: str, exercises: list[dict[str, Any]], *, template_id: int | None = None
    ) -> dict[str, Any]:
        new_id = template_id or (len(self.workouts) + 101)
        entry = {"id": new_id, "code": f"CODE_{new_id}", "name": name, "actionNum": len(exercises)}
        self.workouts.append(entry)
        return entry

    async def delete_workout(self, template_id: int | str) -> bool:
        self.workouts = [w for w in self.workouts if int(w["id"]) != int(template_id)]
        return True

    async def get_calendar_month(self, year_month: str) -> list[dict[str, Any]]:
        return list(self.scheduled)

    async def schedule_workout(self, day_str: str, template_code: str, *, schedule: bool = True) -> bool:
        if schedule:
            self.scheduled.append(
                {
                    "date": day_str,
                    "templateReservationList": [
                        {"templateCode": template_code, "templateName": template_code, "isFinish": 0}
                    ],
                }
            )
        return True

    async def get_training_records(self, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return [
            {
                "id": 9001,
                "date": "2026-12-29",
                "title": self.workouts[0]["name"],
                "totalCapacity": self._session_volume,
                "calorie": 295,
                "duration": 2400,
                "trainingType": 2,
            }
        ]

    async def get_training_detail(self, training_id: int | str, training_type: str = "custom") -> Any:
        return [
            {
                "groupId": 501,
                "actionName": "Flat Bench Press",
                "completionMethod": 1,
                "dataStatType": 0,
                "finishedReps": [
                    {
                        "targetCount": 10,
                        "finishedCount": 10,
                        "time": 35,
                        "trainingInfoDetail": {
                            "leftWeights": [20.0, 20.0],
                            "rightWeights": [20.0, 20.0],
                            "leftWatts": [240.0],
                            "rightWatts": [245.0],
                        },
                    }
                ],
            }
        ]

    async def get_muscle_fatigue(self) -> list[dict[str, Any]]:
        return [{"trainingPartName": self._peak_muscle, "fatigueValue": 65}]

    async def get_health_score(self) -> dict[str, Any]:
        return {"healthScore": 90}

    async def get_recovery(self, day_str: str | None = None) -> dict[str, Any]:
        return {"recoveryScore": 86}

    async def get_sleep(self, day_str: str | None = None) -> dict[str, Any]:
        return {"sleepScore": 82}


@pytest.mark.asyncio
async def test_addon_web_rest_exports_and_mcp(tmp_path: Path) -> None:
    fake = FakeSpeedianceClient()
    app = create_app(
        data_dir=tmp_path,
        options={"enable_mcp": True, "api_token": "secret-token"},
        client_override=fake,  # type: ignore[arg-type]
    )
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/")
        assert resp.status == 200
        html = await resp.text()
        assert "Speediance Gym Manager" in html
        assert "user-switcher" in html

        unauth = await client.get("/api/status")
        assert unauth.status == 401

        ingress_ok = await client.get("/api/status", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"})
        assert ingress_ok.status == 200
        status_data = await ingress_ok.json()
        assert status_data["device_model"] == "gym_monster_3"
        assert status_data["unit"] == "kg"

        auth_h = {"Authorization": "Bearer secret-token"}

        snap_resp = await client.get("/api/ha/snapshot", headers=auth_h)
        assert snap_resp.status == 200
        snap = await snap_resp.json()
        assert snap["custom_workouts_count"] == 1
        assert snap["muscle_fatigue_peak_part"] == "Chest"

        ex_resp = await client.get("/api/exercises?q=bench", headers=auth_h)
        assert ex_resp.status == 200
        ex_data = await ex_resp.json()
        assert ex_data["count"] == 1
        assert ex_data["exercises"][0]["title"] == "Flat Bench Press"

        mark_resp = await client.post(
            "/api/exercises/501/mark",
            headers=auth_h,
            json={"favorite": True, "note": "Keep elbows tucked"},
        )
        assert mark_resp.status == 200
        assert (await mark_resp.json())["mark"]["favorite"] is True

        det_resp = await client.get("/api/history/9001?date=2026-12-29", headers=auth_h)
        assert det_resp.status == 200
        det = await det_resp.json()
        assert det["exercises"][0]["max_weight"] == 40.0

        csv_resp = await client.get("/api/export/history.csv", headers=auth_h)
        assert csv_resp.status == 200
        assert "volume_kg" in (await csv_resp.text())

        ics_resp = await client.get("/api/calendar.ics", headers=auth_h)
        assert ics_resp.status == 200
        ics_text = await ics_resp.text()
        assert "BEGIN:VCALENDAR" in ics_text
        assert "SUMMARY:GM3 Upper Push" in ics_text

        init_resp = await client.post(
            "/mcp",
            headers=auth_h,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert init_resp.status == 200
        assert (await init_resp.json())["result"]["serverInfo"]["name"] == "speediance-ha-manager"

        list_resp = await client.post(
            "/mcp",
            headers=auth_h,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        tools = (await list_resp.json())["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert {"list_users", "get_training_summary", "create_workout", "schedule_workout", "get_personal_bests"} <= tool_names

        call_resp = await client.post(
            "/mcp",
            headers=auth_h,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_personal_bests", "arguments": {"limit": 10}},
            },
        )
        call_data = await call_resp.json()
        assert call_data["result"]["isError"] is False
        assert "Flat Bench Press" in call_data["result"]["content"][0]["text"]


@pytest.mark.asyncio
async def test_multi_user_display_switching_and_isolation(tmp_path: Path) -> None:
    alex_client = FakeSpeedianceClient(
        email="alex@example.com",
        user_id="101",
        workout_name="Alex Heavy Push",
        session_volume=5400.0,
        peak_muscle="Chest",
    )
    sam_client = FakeSpeedianceClient(
        email="sam@example.com",
        user_id="202",
        workout_name="Sam Lower Glutes",
        session_volume=4100.0,
        peak_muscle="Legs",
    )
    app = create_app(
        data_dir=tmp_path,
        options={"enable_mcp": True, "api_token": ""},
        profiles_override={
            "alex": {"id": "alex", "name": "Alex", "avatar_color": "#0284c7", "client": alex_client},
            "sam": {"id": "sam", "name": "Sam", "avatar_color": "#7c3aed", "client": sam_client},
        },
    )
    async with TestClient(TestServer(app)) as client:
        # 1. List users
        u_resp = await client.get("/api/users")
        assert u_resp.status == 200
        users = (await u_resp.json())["users"]
        assert [u["id"] for u in users] == ["alex", "sam"]

        # 2. Display overview for Alex
        alex_ov = await (await client.get("/api/display/overview?user=alex&month=2026-12")).json()
        assert alex_ov["active_user"] == "alex"
        assert alex_ov["snapshot"]["weekly_volume"] == 5400.0
        assert alex_ov["snapshot"]["muscle_fatigue_peak_part"] == "Chest"
        assert alex_ov["snapshot"]["next_scheduled_workout"]["title"] == "Alex Heavy Push"

        # 3. Display overview for Sam via header
        sam_ov = await (
            await client.get(
                "/api/display/overview?month=2026-12",
                headers={"X-Speediance-User": "sam"},
            )
        ).json()
        assert sam_ov["active_user"] == "sam"
        assert sam_ov["snapshot"]["weekly_volume"] == 4100.0
        assert sam_ov["snapshot"]["muscle_fatigue_peak_part"] == "Legs"
        assert sam_ov["snapshot"]["next_scheduled_workout"]["title"] == "Sam Lower Glutes"

        # 4. Per-user PR isolation
        await client.get("/api/history/9001?user=alex&date=2026-12-29")
        alex_snap = await (await client.get("/api/ha/snapshot?user=alex")).json()
        sam_snap = await (await client.get("/api/ha/snapshot?user=sam")).json()
        assert len(alex_snap["personal_bests"]) == 1
        assert len(sam_snap["personal_bests"]) == 0

        # 5. MCP list_users & targeted user call
        mcp_users = await (
            await client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "list_users", "arguments": {}},
                },
            )
        ).json()
        assert "Sam" in mcp_users["result"]["content"][0]["text"]
