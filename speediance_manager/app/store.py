"""SQLite persistence layer for Speediance Gym Manager Add-on (multi-user aware).

Stores:
- Multi-user profile metadata & tokens in users.json (chmod 0600)
- Shared exercise library cache (per device_type)
- Per-user exercise marks (favorite / avoided / personal notes)
- Per-user cached personal bests (avoiding Speediance's weekly-rolled stat bug)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any


class SpeedianceStore:
    """Lightweight SQLite + JSON store supporting multiple Speediance user profiles."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "speediance_manager.db"
        self.session_path = self.data_dir / "session.json"
        self.profiles_path = self.data_dir / "profiles.json"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS exercise_library (
                    device_type INTEGER NOT NULL,
                    exercise_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    category_name TEXT NOT NULL DEFAULT '',
                    muscle_group TEXT NOT NULL DEFAULT '',
                    is_unilateral INTEGER NOT NULL DEFAULT 0,
                    data_stat_type INTEGER NOT NULL DEFAULT 0,
                    recommended_weight REAL,
                    recommended_level INTEGER,
                    img TEXT,
                    raw_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (device_type, exercise_id)
                );

                CREATE TABLE IF NOT EXISTS exercise_marks_v2 (
                    profile_id TEXT NOT NULL,
                    exercise_id INTEGER NOT NULL,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    avoided INTEGER NOT NULL DEFAULT 0,
                    avoid_reason TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (profile_id, exercise_id)
                );

                CREATE TABLE IF NOT EXISTS exercise_prs_v2 (
                    profile_id TEXT NOT NULL,
                    exercise_id INTEGER NOT NULL,
                    exercise_name TEXT NOT NULL,
                    best_weight REAL NOT NULL DEFAULT 0,
                    best_volume REAL NOT NULL DEFAULT 0,
                    best_date TEXT NOT NULL DEFAULT '',
                    sessions_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (profile_id, exercise_id)
                );

                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    # ── Multi-User Profile Persistence ────────────────────────────────────────

    def load_profiles(self) -> dict[str, dict[str, Any]]:
        if self.profiles_path.exists():
            try:
                data = json.loads(self.profiles_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                return {}
        # Migrate legacy single-user session.json if present
        legacy = self.load_session()
        if legacy:
            return {"default": {"id": "default", "name": legacy.get("name") or "Primary User", **legacy}}
        return {}

    def save_profiles(self, profiles: dict[str, dict[str, Any]]) -> None:
        self.profiles_path.write_text(json.dumps(profiles, indent=2), encoding="utf-8")
        try:
            os.chmod(self.profiles_path, 0o600)
        except OSError:
            pass

    def upsert_profile(self, profile_id: str, payload: dict[str, Any]) -> None:
        profiles = self.load_profiles()
        existing = profiles.get(profile_id, {})
        merged = {**existing, **payload, "id": profile_id}
        profiles[profile_id] = merged
        self.save_profiles(profiles)

    def delete_profile(self, profile_id: str) -> None:
        profiles = self.load_profiles()
        if profile_id in profiles:
            profiles.pop(profile_id, None)
            self.save_profiles(profiles)
        with self._connect() as conn:
            conn.execute("DELETE FROM exercise_marks_v2 WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM exercise_prs_v2 WHERE profile_id = ?", (profile_id,))

    # Legacy single-user helpers kept for compatibility
    def load_session(self) -> dict[str, Any]:
        if not self.session_path.exists():
            return {}
        try:
            return json.loads(self.session_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_session(self, payload: dict[str, Any], *, profile_id: str = "default") -> None:
        self.upsert_profile(profile_id, payload)

    def clear_session_tokens(self, *, profile_id: str = "default") -> None:
        profiles = self.load_profiles()
        if profile_id in profiles:
            profiles[profile_id]["token"] = ""
            profiles[profile_id]["user_id"] = ""
            self.save_profiles(profiles)

    # ── Exercise Library Cache (Shared by device_type) ────────────────────────

    def save_library(self, device_type: int, exercises: list[dict[str, Any]]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("DELETE FROM exercise_library WHERE device_type = ?", (device_type,))
            rows = []
            for ex in exercises:
                ex_id = ex.get("id")
                if ex_id is None:
                    continue
                rows.append(
                    (
                        int(device_type),
                        int(ex_id),
                        str(ex.get("title") or ex.get("name") or ""),
                        str(ex.get("category_name") or ""),
                        str(ex.get("muscle_group") or ex.get("mainMuscleName") or ""),
                        1 if ex.get("isLeftRight") == 1 else 0,
                        int(ex.get("dataStatType") or 0),
                        ex.get("recommendedWeight"),
                        ex.get("recommendedLevel"),
                        ex.get("img") or ex.get("picture") or "",
                        json.dumps(ex, ensure_ascii=False),
                        now,
                    )
                )
            conn.executemany(
                """
                INSERT OR REPLACE INTO exercise_library (
                    device_type, exercise_id, title, category_name, muscle_group,
                    is_unilateral, data_stat_type, recommended_weight, recommended_level,
                    img, raw_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (f"library_updated_{device_type}", now),
            )
        return len(rows)

    def get_library_updated_at(self, device_type: int) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (f"library_updated_{device_type}",),
            ).fetchone()
            return str(row["value"]) if row else None

    def search_library(
        self,
        device_type: int,
        *,
        profile_id: str = "default",
        query: str = "",
        category: str = "",
        favorites_only: bool = False,
        hide_avoided: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["e.device_type = ?"]
        params: list[Any] = [profile_id, int(device_type)]

        if query.strip():
            like = f"%{query.strip().lower()}%"
            clauses.append(
                "(LOWER(e.title) LIKE ? OR LOWER(e.category_name) LIKE ? OR LOWER(e.muscle_group) LIKE ?)"
            )
            params.extend([like, like, like])

        if category.strip():
            clauses.append("LOWER(e.category_name) = ?")
            params.append(category.strip().lower())

        if favorites_only:
            clauses.append("COALESCE(m.favorite, 0) = 1")
        if hide_avoided:
            clauses.append("COALESCE(m.avoided, 0) = 0")

        sql = f"""
            SELECT
                e.exercise_id AS id,
                e.title,
                e.category_name AS category,
                e.muscle_group,
                e.is_unilateral,
                e.data_stat_type,
                e.recommended_weight AS recommended_weight_kg,
                e.recommended_level,
                e.img,
                COALESCE(m.favorite, 0) AS favorite,
                COALESCE(m.avoided, 0) AS avoided,
                COALESCE(m.avoid_reason, '') AS avoid_reason,
                COALESCE(m.note, '') AS note
            FROM exercise_library e
            LEFT JOIN exercise_marks_v2 m
                ON m.exercise_id = e.exercise_id AND m.profile_id = ?
            WHERE {' AND '.join(clauses)}
            ORDER BY COALESCE(m.favorite, 0) DESC, e.title ASC
            LIMIT ?
        """
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                **dict(r),
                "is_unilateral": bool(r["is_unilateral"]),
                "favorite": bool(r["favorite"]),
                "avoided": bool(r["avoided"]),
            }
            for r in rows
        ]

    def get_library_categories(self, device_type: int) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT category_name
                FROM exercise_library
                WHERE device_type = ? AND category_name != ''
                ORDER BY category_name ASC
                """,
                (int(device_type),),
            ).fetchall()
        return [str(r["category_name"]) for r in rows]

    def get_library_count(self, device_type: int) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM exercise_library WHERE device_type = ?",
                (int(device_type),),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    # ── Exercise Marks (Per User Profile) ─────────────────────────────────────

    def set_exercise_mark(
        self,
        exercise_id: int,
        *,
        profile_id: str = "default",
        favorite: bool | None = None,
        avoided: bool | None = None,
        avoid_reason: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM exercise_marks_v2 WHERE profile_id = ? AND exercise_id = ?",
                (profile_id, int(exercise_id)),
            ).fetchone()
            cur_fav = bool(existing["favorite"]) if existing else False
            cur_avoid = bool(existing["avoided"]) if existing else False
            cur_reason = str(existing["avoid_reason"]) if existing else ""
            cur_note = str(existing["note"]) if existing else ""

            new_fav = cur_fav if favorite is None else bool(favorite)
            new_avoid = cur_avoid if avoided is None else bool(avoided)
            new_reason = cur_reason if avoid_reason is None else str(avoid_reason)
            new_note = cur_note if note is None else str(note)

            conn.execute(
                """
                INSERT OR REPLACE INTO exercise_marks_v2
                    (profile_id, exercise_id, favorite, avoided, avoid_reason, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (profile_id, int(exercise_id), int(new_fav), int(new_avoid), new_reason, new_note, now),
            )
        return {
            "profile_id": profile_id,
            "exercise_id": int(exercise_id),
            "favorite": new_fav,
            "avoided": new_avoid,
            "avoid_reason": new_reason,
            "note": new_note,
            "updated_at": now,
        }

    # ── Personal Bests Cache (Per User Profile) ───────────────────────────────

    def record_session_prs(
        self,
        session_date: str,
        normalized_exercises: list[dict[str, Any]],
        *,
        profile_id: str = "default",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for ex in normalized_exercises:
                gid = ex.get("group_id")
                if gid is None:
                    continue
                name = str(ex.get("name") or "Exercise")
                max_w = float(ex.get("max_weight") or 0)
                vol = float(ex.get("total_volume") or 0)
                existing = conn.execute(
                    "SELECT * FROM exercise_prs_v2 WHERE profile_id = ? AND exercise_id = ?",
                    (profile_id, int(gid)),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO exercise_prs_v2
                            (profile_id, exercise_id, exercise_name, best_weight, best_volume, best_date, sessions_count, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (profile_id, int(gid), name, max_w, vol, session_date, now),
                    )
                else:
                    best_w = max(float(existing["best_weight"]), max_w)
                    best_v = max(float(existing["best_volume"]), vol)
                    best_d = (
                        session_date
                        if max_w >= float(existing["best_weight"])
                        else str(existing["best_date"])
                    )
                    conn.execute(
                        """
                        UPDATE exercise_prs_v2
                        SET exercise_name = ?, best_weight = ?, best_volume = ?,
                            best_date = ?, sessions_count = sessions_count + 1, updated_at = ?
                        WHERE profile_id = ? AND exercise_id = ?
                        """,
                        (name, best_w, best_v, best_d, now, profile_id, int(gid)),
                    )

    def get_personal_bests(self, limit: int = 20, *, profile_id: str = "default") -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT exercise_id, exercise_name, best_weight, best_volume, best_date, sessions_count
                FROM exercise_prs_v2
                WHERE profile_id = ?
                ORDER BY best_weight DESC, best_volume DESC
                LIMIT ?
                """,
                (profile_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]
