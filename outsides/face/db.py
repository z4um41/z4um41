"""Face's own relational database store (dedicated Postgres DB via FACE_DATABASE_URL, or SQLite face.db).

Respects ZAUM's strict severability rule: `outsides/face/` never imports `api.*`, `inside.*`, or `apis.*`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .blocked import normalize_phone

_SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS trusted_callers (
    phone_norm TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'owner',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blocked_callers (
    phone_norm TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS people (
    person_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    phone_norm TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    edge_id TEXT PRIMARY KEY,
    src_id TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    ts TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS connector_prefs (
    connector TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unlock_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner_unlocked INTEGER NOT NULL DEFAULT 0,
    unlocked_at TEXT
);
CREATE TABLE IF NOT EXISTS call_logs (
    call_sid TEXT PRIMARY KEY,
    direction TEXT NOT NULL DEFAULT '',
    from_norm TEXT NOT NULL DEFAULT '',
    to_norm TEXT NOT NULL DEFAULT '',
    caller_name_cnam TEXT NOT NULL DEFAULT '',
    stir_verstat TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    raw_metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS call_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_sid TEXT NOT NULL,
    event_type TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_call_events_call_sid ON call_events (call_sid, ts_ms);
"""

_SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS trusted_callers (
    phone_norm TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'owner',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS blocked_callers (
    phone_norm TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS people (
    person_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    phone_norm TEXT NOT NULL DEFAULT '',
    meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS edges (
    edge_id TEXT PRIMARY KEY,
    src_id TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    meta_json JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE IF NOT EXISTS connector_prefs (
    connector TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS unlock_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner_unlocked BOOLEAN NOT NULL DEFAULT FALSE,
    unlocked_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS call_logs (
    call_sid TEXT PRIMARY KEY,
    direction TEXT NOT NULL DEFAULT '',
    from_norm TEXT NOT NULL DEFAULT '',
    to_norm TEXT NOT NULL DEFAULT '',
    caller_name_cnam TEXT NOT NULL DEFAULT '',
    stir_verstat TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    raw_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS call_events (
    event_id BIGSERIAL PRIMARY KEY,
    call_sid TEXT NOT NULL,
    event_type TEXT NOT NULL,
    ts_ms BIGINT NOT NULL,
    detail_json JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_call_events_call_sid ON call_events (call_sid, ts_ms);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_memory_dir(memory_dir: str | Path | None) -> Path:
    return Path(str(memory_dir)) if memory_dir is not None else Path(os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))


class FaceDB:
    """Dedicated relational database owned strictly by `outsides/face/`."""

    def __init__(
        self,
        memory_dir: str | Path | None = None,
        *,
        database_url: str | None = None,
        lazy: bool = False,
    ) -> None:
        self.memory_dir = _resolve_memory_dir(memory_dir)
        self.database_url = (
            database_url if database_url is not None else os.environ.get("FACE_DATABASE_URL", "")
        ).strip()
        self.sqlite_path = self.memory_dir / "face.db"
        self._pg_pool: Any = None
        if not self.database_url and not lazy:
            self._ensure_sqlite()

    @property
    def backend(self) -> str:
        return "postgres" if self.database_url else "sqlite"

    def _connect_sqlite(self) -> sqlite3.Connection:
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.sqlite_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_sqlite(self) -> None:
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            conn.commit()
        self._migrate_legacy_json_sqlite()

    def _migrate_legacy_json_sqlite(self) -> None:
        """One-way idempotent import from legacy JSON files into face.db."""
        tc_path = self.memory_dir / "trusted_callers.json"
        if tc_path.is_file():
            try:
                data = json.loads(tc_path.read_text(encoding="utf-8"))
                nums = data.get("owner_numbers") if isinstance(data, dict) else []
                if nums:
                    with self._connect_sqlite() as conn:
                        existing = conn.execute("SELECT COUNT(*) FROM trusted_callers").fetchone()[0]
                        if existing == 0:
                            now = _now_iso()
                            for raw in nums:
                                norm = normalize_phone(str(raw or ""))
                                if norm:
                                    conn.execute(
                                        "INSERT OR IGNORE INTO trusted_callers (phone_norm, label, role, created_at) VALUES (?, '', 'owner', ?)",
                                        (norm, now),
                                    )
                            conn.commit()
            except (OSError, ValueError):
                pass

        us_path = self.memory_dir / "unlock_state.json"
        if us_path.is_file():
            try:
                data = json.loads(us_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("owner_unlocked"):
                    with self._connect_sqlite() as conn:
                        existing = conn.execute("SELECT COUNT(*) FROM unlock_state").fetchone()[0]
                        if existing == 0:
                            conn.execute(
                                "INSERT OR REPLACE INTO unlock_state (id, owner_unlocked, unlocked_at) VALUES (1, 1, ?)",
                                (str(data.get("unlocked_at") or _now_iso()),),
                            )
                            conn.commit()
            except (OSError, ValueError):
                pass

    # --- Sync API (SQLite backend) ---

    def list_owner_numbers(self) -> tuple[str, ...]:
        if not self.sqlite_path.is_file():
            return ()
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            rows = conn.execute(
                "SELECT phone_norm FROM trusted_callers WHERE role = 'owner' ORDER BY created_at ASC"
            ).fetchall()
        return tuple(str(r["phone_norm"]) for r in rows)

    def save_owner_numbers(self, numbers: list[str] | tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in numbers:
            norm = normalize_phone(str(raw or ""))
            if norm and norm not in seen:
                seen.add(norm)
                cleaned.append(norm)
        now = _now_iso()
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            conn.execute("DELETE FROM trusted_callers WHERE role = 'owner'")
            for norm in cleaned:
                conn.execute(
                    "INSERT INTO trusted_callers (phone_norm, label, role, created_at) VALUES (?, '', 'owner', ?)",
                    (norm, now),
                )
            conn.commit()
        return tuple(cleaned)

    def get_unlock_state(self) -> dict[str, Any]:
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            row = conn.execute("SELECT owner_unlocked, unlocked_at FROM unlock_state WHERE id = 1").fetchone()
        if row is None:
            return {"owner_unlocked": False, "unlocked_at": None}
        return {"owner_unlocked": bool(row["owner_unlocked"]), "unlocked_at": row["unlocked_at"]}

    def set_unlock_state(self, *, owner_unlocked: bool, unlocked_at: str | None = None) -> dict[str, Any]:
        ts = unlocked_at or (_now_iso() if owner_unlocked else None)
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            conn.execute(
                "INSERT OR REPLACE INTO unlock_state (id, owner_unlocked, unlocked_at) VALUES (1, ?, ?)",
                (1 if owner_unlocked else 0, ts),
            )
            conn.commit()
        return {"owner_unlocked": bool(owner_unlocked), "unlocked_at": ts}

    def log_call(
        self,
        *,
        call_sid: str,
        direction: str = "",
        from_norm: str = "",
        to_norm: str = "",
        caller_name_cnam: str = "",
        stir_verstat: str = "",
        decision: str = "",
        raw_metadata: dict[str, Any] | None = None,
    ) -> None:
        """Persist complete raw Twilio call metadata + accept/reject screening decision."""
        sid = str(call_sid or "").strip()
        if not sid:
            return
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            conn.execute(
                """INSERT OR REPLACE INTO call_logs
                   (call_sid, direction, from_norm, to_norm, caller_name_cnam, stir_verstat, decision, raw_metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    str(direction or ""),
                    normalize_phone(from_norm),
                    normalize_phone(to_norm),
                    str(caller_name_cnam or ""),
                    str(stir_verstat or ""),
                    str(decision or ""),
                    json.dumps(raw_metadata or {}, sort_keys=True, default=str),
                    _now_iso(),
                ),
            )
            conn.commit()

    def log_call_event(
        self,
        *,
        call_sid: str,
        event_type: str,
        ts_ms: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Record an exact millisecond audio/barge-in/playback event for side-by-side timelines."""
        sid = str(call_sid or "").strip()
        if not sid:
            return
        stamp = int(ts_ms) if ts_ms is not None else (time.time_ns() // 1_000_000)
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            conn.execute(
                "INSERT INTO call_events (call_sid, event_type, ts_ms, detail_json) VALUES (?, ?, ?, ?)",
                (sid, str(event_type), stamp, json.dumps(detail or {}, sort_keys=True, default=str)),
            )
            conn.commit()

    def list_call_events(self, call_sid: str) -> list[dict[str, Any]]:
        sid = str(call_sid or "").strip()
        if not sid:
            return []
        with self._connect_sqlite() as conn:
            conn.executescript(_SCHEMA_SQLITE)
            rows = conn.execute(
                "SELECT event_type, ts_ms, detail_json FROM call_events WHERE call_sid = ? ORDER BY ts_ms ASC, event_id ASC",
                (sid,),
            ).fetchall()
        return [
            {
                "event_type": str(r["event_type"]),
                "ts_ms": int(r["ts_ms"]),
                "detail": json.loads(r["detail_json"] or "{}"),
            }
            for r in rows
        ]

    # --- Async Postgres API (when FACE_DATABASE_URL is configured) ---

    async def async_init(self) -> None:
        if not self.database_url:
            self._ensure_sqlite()
            return
        import asyncpg

        self._pg_pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=4)
        async with self._pg_pool.acquire() as conn:
            await conn.execute(_SCHEMA_PG)
        await self.async_sync_from_postgres()

    async def async_sync_from_postgres(self) -> None:
        """Hydrate the local SQLite mirror from Postgres so sync read paths stay deadlock-free."""
        if self._pg_pool is None:
            return
        self._ensure_sqlite()
        async with self._pg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT phone_norm FROM trusted_callers WHERE role = 'owner' ORDER BY created_at ASC"
            )
            u_row = await conn.fetchrow("SELECT owner_unlocked, unlocked_at FROM unlock_state WHERE id = 1")
        nums = [str(r["phone_norm"]) for r in rows]
        self.save_owner_numbers(nums)
        if u_row is not None:
            self.set_unlock_state(
                owner_unlocked=bool(u_row["owner_unlocked"]),
                unlocked_at=u_row["unlocked_at"].isoformat() if u_row["unlocked_at"] else None,
            )

    async def async_set_unlock_state(self, *, owner_unlocked: bool, unlocked_at: str | None = None) -> dict[str, Any]:
        state = self.set_unlock_state(owner_unlocked=owner_unlocked, unlocked_at=unlocked_at)
        if self._pg_pool is not None:
            ts_dt = datetime.fromisoformat(state["unlocked_at"]) if state["unlocked_at"] else None
            async with self._pg_pool.acquire() as conn:
                await conn.execute(
                    """INSERT INTO unlock_state (id, owner_unlocked, unlocked_at)
                       VALUES (1, $1, $2)
                       ON CONFLICT (id) DO UPDATE
                       SET owner_unlocked = EXCLUDED.owner_unlocked,
                           unlocked_at = EXCLUDED.unlocked_at""",
                    bool(state["owner_unlocked"]),
                    ts_dt,
                )
        return state

    async def async_log_call(
        self,
        *,
        call_sid: str,
        direction: str = "",
        from_norm: str = "",
        to_norm: str = "",
        caller_name_cnam: str = "",
        stir_verstat: str = "",
        decision: str = "",
        raw_metadata: dict[str, Any] | None = None,
    ) -> None:
        """Persist Twilio call metadata to SQLite mirror and Postgres (when active)."""
        self.log_call(
            call_sid=call_sid,
            direction=direction,
            from_norm=from_norm,
            to_norm=to_norm,
            caller_name_cnam=caller_name_cnam,
            stir_verstat=stir_verstat,
            decision=decision,
            raw_metadata=raw_metadata,
        )
        sid = str(call_sid or "").strip()
        if not sid or self._pg_pool is None:
            return
        async with self._pg_pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO call_logs
                   (call_sid, direction, from_norm, to_norm, caller_name_cnam, stir_verstat, decision, raw_metadata_json)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                   ON CONFLICT (call_sid) DO UPDATE
                   SET decision = EXCLUDED.decision,
                       stir_verstat = EXCLUDED.stir_verstat,
                       caller_name_cnam = EXCLUDED.caller_name_cnam,
                       raw_metadata_json = EXCLUDED.raw_metadata_json""",
                sid,
                str(direction or ""),
                normalize_phone(from_norm),
                normalize_phone(to_norm),
                str(caller_name_cnam or ""),
                str(stir_verstat or ""),
                str(decision or ""),
                json.dumps(raw_metadata or {}, sort_keys=True, default=str),
            )

    async def async_log_call_event(
        self,
        *,
        call_sid: str,
        event_type: str,
        ts_ms: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Record an exact ms call event to SQLite mirror and Postgres (when active)."""
        sid = str(call_sid or "").strip()
        if not sid:
            return
        stamp = int(ts_ms) if ts_ms is not None else (time.time_ns() // 1_000_000)
        self.log_call_event(call_sid=sid, event_type=event_type, ts_ms=stamp, detail=detail)
        if self._pg_pool is None:
            return
        async with self._pg_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO call_events (call_sid, event_type, ts_ms, detail_json) VALUES ($1, $2, $3, $4::jsonb)",
                sid,
                str(event_type),
                stamp,
                json.dumps(detail or {}, sort_keys=True, default=str),
            )

    async def async_save_owner_numbers(self, numbers: list[str] | tuple[str, ...]) -> tuple[str, ...]:
        cleaned = self.save_owner_numbers(numbers)
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("DELETE FROM trusted_callers WHERE role = 'owner'")
                    for norm in cleaned:
                        await conn.execute(
                            "INSERT INTO trusted_callers (phone_norm, label, role) VALUES ($1, '', 'owner')",
                            norm,
                        )
        return cleaned

    async def async_close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
