"""Tests for coordinator metric computation and Home Assistant manifest/config validity."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.speediance.coordinator import compute_training_summary


def test_compute_training_summary_metrics() -> None:
    today = date(2026, 12, 30)  # Wednesday
    records = [
        {
            "id": 10,
            "date": "2026-12-30",
            "title": "Upper Push",
            "totalCapacity": 4200.5,
            "calorie": 310,
            "duration": 2700,
            "trainingType": 2,
        },
        {
            "id": 9,
            "date": "2026-12-29",
            "title": "Lower Power",
            "totalCapacity": 5800.0,
            "calorie": 410,
            "duration": 3000,
            "trainingType": 2,
        },
        {
            "id": 8,
            "date": "2026-12-28",
            "title": "Core & Row",
            "totalCapacity": 1500.0,
            "calorie": 200,
            "duration": 1800,
            "trainingType": 1,
        },
        {
            "id": 7,
            "date": "2026-12-20",
            "title": "Earlier Month Session",
            "totalCapacity": 3000.0,
            "calorie": 250,
            "duration": 2100,
            "trainingType": 2,
        },
    ]
    workouts = [
        {"id": 1, "code": "UPPER1", "name": "Upper Push", "actionNum": 6, "totalCapacity": 4000},
        {"id": 2, "code": "LOWER1", "name": "Lower Power", "actionNum": 5, "totalCapacity": 5500},
    ]
    calendar_raw = [
        {
            "date": "2026-12-31",
            "templateReservationList": [
                {"templateCode": "LOWER1", "templateName": "Lower Power", "isFinish": 0}
            ],
        }
    ]
    fatigue = [
        {"trainingPartName": "Chest", "fatigueValue": 78},
        {"trainingPartName": "Back", "fatigueValue": 42},
    ]

    summary = compute_training_summary(
        records=records,
        workouts=workouts,
        calendar_raw=calendar_raw,
        muscle_fatigue=fatigue,
        profile={"nickName": "Alex", "weight": 82.5, "unit": 0},
        recovery={"recoveryScore": 84},
        sleep={"sleepScore": 79},
        health_score={"healthScore": 88},
        today=today,
    )

    assert summary["streak_days"] == 3
    assert summary["trained_today"] is True
    assert summary["weekly_sessions"] == 3
    assert summary["weekly_volume"] == 11500.5
    assert summary["weekly_calories"] == 920.0
    assert summary["monthly_sessions"] == 4
    assert summary["monthly_volume"] == 14500.5
    assert summary["custom_workouts_count"] == 2
    assert summary["last_workout"]["title"] == "Upper Push"
    assert summary["next_scheduled_workout"]["date"] == "2026-12-31"
    assert summary["next_scheduled_workout"]["template_code"] == "LOWER1"
    assert summary["muscle_fatigue_peak_part"] == "Chest"
    assert summary["muscle_fatigue_peak_value"] == 78.0
    assert summary["recovery_score"] == 84
    assert summary["sleep_score"] == 79
    assert summary["body_weight"] == 82.5
    # Calendar contains 1 scheduled + 4 completed events
    assert len(summary["calendar_events"]) == 5


def test_json_manifests_valid() -> None:
    json_files = [
        ROOT / "hacs.json",
        ROOT / "custom_components" / "speediance" / "manifest.json",
        ROOT / "custom_components" / "speediance" / "strings.json",
        ROOT / "custom_components" / "speediance" / "translations" / "en.json",
    ]
    for path in json_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)

    manifest = json.loads((ROOT / "custom_components/speediance/manifest.json").read_text())
    assert manifest["domain"] == "speediance"
    assert manifest["config_flow"] is True
