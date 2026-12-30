"""Face's own relational database store (dedicated Postgres DB via FACE_DATABASE_URL, or SQLite face.db).

Respects ZAUM's strict severability rule: `outsides/face/` never imports `api.*`, `inside.*`, or `apis.*`.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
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
    claim_status TEXT NOT NULL DEFAULT 'provisional',
    preferred_language TEXT NOT NULL DEFAULT '',
    key_binding_id TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS participant_turns (
    turn_id TEXT PRIMARY KEY,
    scope_id TEXT NOT NULL,
    author_person_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    tool_notes_json TEXT NOT NULL DEFAULT '[]',
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_participant_turns_scope ON participant_turns (scope_id, timestamp);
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
CREATE TABLE IF NOT EXISTS onboarding_invites (
    token_hash TEXT PRIMARY KEY,
    person_id TEXT NOT NULL,
    created_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    redeemed_at TEXT,
    key_binding_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS person_quotas (
    person_id TEXT PRIMARY KEY,
    max_turns_per_day INTEGER,
    max_seconds_per_day REAL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS person_usage (
    person_id TEXT NOT NULL,
    usage_day TEXT NOT NULL,
    turns_used INTEGER NOT NULL DEFAULT 0,
    seconds_used REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (person_id, usage_day)
);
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
    claim_status TEXT NOT NULL DEFAULT 'provisional',
    preferred_language TEXT NOT NULL DEFAULT '',
    key_binding_id TEXT NOT NULL DEFAULT '',
    meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS participant_turns (
    turn_id TEXT PRIMARY KEY,
    scope_id TEXT NOT NULL,
    author_person_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    tool_notes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_participant_turns_scope ON participant_turns (scope_id, timestamp);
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
CREATE TABLE IF NOT EXISTS onboarding_invites (
    token_hash TEXT PRIMARY KEY,
    person_id TEXT NOT NULL,
    created_by TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    redeemed_at TIMESTAMPTZ,
    key_binding_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS person_quotas (
    person_id TEXT PRIMARY KEY,
    max_turns_per_day INTEGER,
    max_seconds_per_day DOUBLE PRECISION,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS person_usage (
    person_id TEXT NOT NULL,
    usage_day TEXT NOT NULL,
    turns_used INTEGER NOT NULL DEFAULT 0,
    seconds_used DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    PRIMARY KEY (person_id, usage_day)
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


VALID_CLAIM_STATUSES: frozenset[str] = frozenset({"provisional", "claimed", "independent"})


def private_scope_id(person_id: str) -> str:
    """Canonical private memory scope owned strictly by one person."""
    pid = str(person_id or "").strip()
    if not pid:
        raise ValueError("person_id is required")
    return f"private:{pid}"


def shared_scope_id(person_a: str, person_b: str) -> str:
    """Canonical order-independent co-owned memory scope for two participants."""
    a = str(person_a or "").strip()
    b = str(person_b or "").strip()
    if not a or not b:
        raise ValueError("both participant IDs are required")
    if ":" in a or ":" in b:
        raise ValueError("participant IDs must not contain ':'")
    first, second = sorted((a, b))
    return f"shared:{first}:{second}"


def scope_allows_viewer(scope_id: str, viewer_person_id: str) -> bool:
    """Return True iff `viewer_person_id` is authorized to read `scope_id`."""
    sid = str(scope_id or "").strip()
    viewer = str(viewer_person_id or "").strip()
    if not sid or not viewer:
        return False
    if sid.startswith("private:"):
        return sid[len("private:"):] == viewer
    if sid.startswith("shared:"):
        parts = sid[len("shared:"):].split(":")
        return len(parts) == 2 and viewer in parts
    return False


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
            # Idempotent migration for pre-#155 people tables.
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(people)").fetchall()}
            for col_name, col_def in (
                ("claim_status", "TEXT NOT NULL DEFAULT 'provisional'"),
                ("preferred_language", "TEXT NOT NULL DEFAULT ''"),
                ("key_binding_id", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE people ADD COLUMN {col_name} {col_def}")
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

    # --- Person-centric memory & auth continuum (#155 Slice 1) ---

    def upsert_person(
        self,
        person_id: str,
        display_name: str,
        *,
        phone_norm: str = "",
        claim_status: str = "provisional",
        preferred_language: str = "",
        key_binding_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create or update a person record along the provisional -> claimed -> independent continuum."""
        pid = str(person_id or "").strip()
        if not pid:
            raise ValueError("person_id is required")
        status = str(claim_status or "provisional").strip().lower()
        if status not in VALID_CLAIM_STATUSES:
            raise ValueError(f"Unsupported claim_status: {status!r}")
        now = _now_iso()
        norm_phone = normalize_phone(phone_norm)
        lang = str(preferred_language or "").strip()
        kbid = str(key_binding_id or "").strip()
        meta_str = json.dumps(meta or {}, sort_keys=True, default=str)
        self._ensure_sqlite()
        with self._connect_sqlite() as conn:
            conn.execute(
                """INSERT INTO people
                   (person_id, display_name, phone_norm, claim_status, preferred_language, key_binding_id, meta_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(person_id) DO UPDATE SET
                       display_name = excluded.display_name,
                       phone_norm = CASE WHEN excluded.phone_norm != '' THEN excluded.phone_norm ELSE people.phone_norm END,
                       claim_status = excluded.claim_status,
                       preferred_language = CASE WHEN excluded.preferred_language != '' THEN excluded.preferred_language ELSE people.preferred_language END,
                       key_binding_id = CASE WHEN excluded.key_binding_id != '' THEN excluded.key_binding_id ELSE people.key_binding_id END,
                       meta_json = excluded.meta_json,
                       updated_at = excluded.updated_at""",
                (pid, str(display_name or pid), norm_phone, status, lang, kbid, meta_str, now),
            )
            conn.commit()
        return self.get_person(pid) or {}

    def get_person(self, person_id: str) -> dict[str, Any] | None:
        pid = str(person_id or "").strip()
        if not pid or not self.sqlite_path.is_file():
            return None
        with self._connect_sqlite() as conn:
            row = conn.execute("SELECT * FROM people WHERE person_id = ?", (pid,)).fetchone()
        if row is None:
            return None
        return {
            "person_id": str(row["person_id"]),
            "display_name": str(row["display_name"]),
            "phone_norm": str(row["phone_norm"]),
            "claim_status": str(row["claim_status"]),
            "preferred_language": str(row["preferred_language"]),
            "key_binding_id": str(row["key_binding_id"]),
            "meta": json.loads(row["meta_json"] or "{}"),
            "updated_at": str(row["updated_at"]),
        }

    def claim_person(
        self,
        person_id: str,
        *,
        key_binding_id: str,
        claim_status: str = "claimed",
    ) -> dict[str, Any]:
        """Graduate an existing person record in place without losing history or language."""
        existing = self.get_person(person_id)
        if existing is None:
            raise KeyError(f"Unknown person_id: {person_id}")
        status = str(claim_status or "claimed").strip().lower()
        if status not in ("claimed", "independent"):
            raise ValueError(f"claim_status must be 'claimed' or 'independent', got {status!r}")
        kbid = str(key_binding_id or "").strip()
        if not kbid:
            raise ValueError("key_binding_id is required to claim a person record")
        return self.upsert_person(
            existing["person_id"],
            existing["display_name"],
            phone_norm=existing["phone_norm"],
            claim_status=status,
            preferred_language=existing["preferred_language"],
            key_binding_id=kbid,
            meta=existing["meta"],
        )

    def append_scoped_turn(
        self,
        *,
        turn_id: str,
        scope_id: str,
        author_person_id: str,
        role: str,
        text: str,
        tool_notes: list[str] | tuple[str, ...] = (),
        timestamp: str | None = None,
    ) -> None:
        """Persist a turn strictly inside its participant-owned scope."""
        if not scope_allows_viewer(scope_id, author_person_id):
            raise PermissionError(f"author {author_person_id!r} is not a participant in scope {scope_id!r}")
        self._ensure_sqlite()
        with self._connect_sqlite() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO participant_turns
                   (turn_id, scope_id, author_person_id, role, text, tool_notes_json, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(turn_id),
                    str(scope_id),
                    str(author_person_id),
                    str(role),
                    str(text),
                    json.dumps(list(tool_notes), ensure_ascii=False),
                    timestamp or _now_iso(),
                ),
            )
            conn.commit()

    def list_scoped_turns(
        self,
        scope_id: str,
        *,
        viewer_person_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Read turns from a scope strictly enforcing participant membership."""
        if not scope_allows_viewer(scope_id, viewer_person_id):
            raise PermissionError(f"viewer {viewer_person_id!r} cannot read scope {scope_id!r}")
        if not self.sqlite_path.is_file():
            return []
        with self._connect_sqlite() as conn:
            rows = conn.execute(
                """SELECT turn_id, scope_id, author_person_id, role, text, tool_notes_json, timestamp
                   FROM participant_turns
                   WHERE scope_id = ?
                   ORDER BY timestamp ASC, turn_id ASC
                   LIMIT ?""",
                (str(scope_id), max(1, int(limit))),
            ).fetchall()
        return [
            {
                "turn_id": str(r["turn_id"]),
                "scope_id": str(r["scope_id"]),
                "author_person_id": str(r["author_person_id"]),
                "role": str(r["role"]),
                "text": str(r["text"]),
                "tool_notes": json.loads(r["tool_notes_json"] or "[]"),
                "timestamp": str(r["timestamp"]),
            }
            for r in rows
        ]

    def create_onboarding_invite(
        self,
        person_id: str,
        *,
        created_by: str = "owner",
        ttl_seconds: int = 900,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Mint a single-use expiring onboarding invite storing only its SHA-256 hash.

        Distinct from owner `send_connect_link` (`/#connect-<connector>`): this lets a
        caller graduate their own `provisional` person record into `claimed` via `/join/<token>`.
        """
        pid = str(person_id or "").strip()
        if not pid:
            raise ValueError("person_id is required")
        if ":" in pid:
            raise ValueError("person_id must not contain ':'")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        stamp = now if now is not None else datetime.now(timezone.utc)
        expires_at = (stamp + timedelta(seconds=int(ttl_seconds))).isoformat()
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        self._ensure_sqlite()
        if self.get_person(pid) is None:
            self.upsert_person(pid, pid, claim_status="provisional")
        with self._connect_sqlite() as conn:
            conn.execute(
                """INSERT INTO onboarding_invites
                   (token_hash, person_id, created_by, expires_at, redeemed_at, key_binding_id)
                   VALUES (?, ?, ?, ?, NULL, '')""",
                (token_hash, pid, str(created_by or "owner").strip(), expires_at),
            )
            conn.commit()
        return {
            "token": raw_token,
            "person_id": pid,
            "expires_at": expires_at,
            "path": f"/join/{raw_token}",
        }

    def redeem_onboarding_invite(
        self,
        token: str,
        *,
        key_binding_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically redeem a single-use onboarding invite and claim the person record.

        IMPORTANT: Any route calling this must bind `key_binding_id` from a verified
        passkey/OIDC/device enrollment — never accept an unverified string from JSON.
        """
        raw = str(token or "").strip()
        if not raw:
            raise ValueError("invite token is required")
        kbid = str(key_binding_id or "").strip()
        if not kbid:
            raise ValueError("key_binding_id is required")
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        stamp = now if now is not None else datetime.now(timezone.utc)
        self._ensure_sqlite()
        with self._connect_sqlite() as conn:
            row = conn.execute(
                "SELECT person_id, expires_at, redeemed_at FROM onboarding_invites WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None:
                raise ValueError("invalid onboarding invite token")
            if row["redeemed_at"] is not None:
                raise ValueError("onboarding invite already redeemed")
            exp_dt = datetime.fromisoformat(str(row["expires_at"]))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if stamp >= exp_dt:
                raise ValueError("onboarding invite expired")
            cur = conn.execute(
                """UPDATE onboarding_invites
                   SET redeemed_at = ?, key_binding_id = ?
                   WHERE token_hash = ? AND redeemed_at IS NULL""",
                (stamp.isoformat(), kbid, token_hash),
            )
            if cur.rowcount != 1:
                raise ValueError("onboarding invite already redeemed")
            conn.commit()
            person_id = str(row["person_id"])
        return self.claim_person(person_id, key_binding_id=kbid, claim_status="claimed")

    def set_person_quota(
        self,
        person_id: str,
        *,
        max_turns_per_day: int | None = None,
        max_seconds_per_day: float | None = None,
    ) -> dict[str, Any]:
        """Configure daily host-sponsored compute quota limits for one person."""
        pid = str(person_id or "").strip()
        if not pid:
            raise ValueError("person_id is required")
        if max_turns_per_day is not None and int(max_turns_per_day) < 0:
            raise ValueError("max_turns_per_day must be non-negative")
        if max_seconds_per_day is not None and float(max_seconds_per_day) < 0.0:
            raise ValueError("max_seconds_per_day must be non-negative")
        now = _now_iso()
        self._ensure_sqlite()
        with self._connect_sqlite() as conn:
            conn.execute(
                """INSERT INTO person_quotas (person_id, max_turns_per_day, max_seconds_per_day, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(person_id) DO UPDATE SET
                       max_turns_per_day = excluded.max_turns_per_day,
                       max_seconds_per_day = excluded.max_seconds_per_day,
                       updated_at = excluded.updated_at""",
                (
                    pid,
                    int(max_turns_per_day) if max_turns_per_day is not None else None,
                    float(max_seconds_per_day) if max_seconds_per_day is not None else None,
                    now,
                ),
            )
            conn.commit()
        return self.check_person_quota(pid)

    def record_person_usage(
        self,
        person_id: str,
        *,
        turns: int = 1,
        seconds: float = 0.0,
        day: str | None = None,
    ) -> dict[str, Any]:
        """Accumulate daily compute usage for one person and return updated quota status."""
        pid = str(person_id or "").strip()
        if not pid:
            raise ValueError("person_id is required")
        usage_day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        t_inc = max(0, int(turns))
        s_inc = max(0.0, float(seconds))
        self._ensure_sqlite()
        with self._connect_sqlite() as conn:
            conn.execute(
                """INSERT INTO person_usage (person_id, usage_day, turns_used, seconds_used)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(person_id, usage_day) DO UPDATE SET
                       turns_used = person_usage.turns_used + excluded.turns_used,
                       seconds_used = person_usage.seconds_used + excluded.seconds_used""",
                (pid, usage_day, t_inc, s_inc),
            )
            conn.commit()
        return self.check_person_quota(pid, day=usage_day)

    def check_person_quota(self, person_id: str, *, day: str | None = None) -> dict[str, Any]:
        """Check whether a person is within their configured daily compute quota."""
        pid = str(person_id or "").strip()
        if not pid:
            raise ValueError("person_id is required")
        usage_day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        max_turns: int | None = None
        max_secs: float | None = None
        turns_used = 0
        secs_used = 0.0
        if self.sqlite_path.is_file():
            with self._connect_sqlite() as conn:
                qrow = conn.execute(
                    "SELECT max_turns_per_day, max_seconds_per_day FROM person_quotas WHERE person_id = ?",
                    (pid,),
                ).fetchone()
                if qrow is not None:
                    max_turns = int(qrow["max_turns_per_day"]) if qrow["max_turns_per_day"] is not None else None
                    max_secs = float(qrow["max_seconds_per_day"]) if qrow["max_seconds_per_day"] is not None else None
                urow = conn.execute(
                    "SELECT turns_used, seconds_used FROM person_usage WHERE person_id = ? AND usage_day = ?",
                    (pid, usage_day),
                ).fetchone()
                if urow is not None:
                    turns_used = int(urow["turns_used"])
                    secs_used = float(urow["seconds_used"])
        allowed = True
        if max_turns is not None and turns_used >= max_turns:
            allowed = False
        if max_secs is not None and secs_used >= max_secs:
            allowed = False
        return {
            "person_id": pid,
            "day": usage_day,
            "allowed": allowed,
            "turns_used": turns_used,
            "seconds_used": secs_used,
            "max_turns_per_day": max_turns,
            "max_seconds_per_day": max_secs,
        }

    def export_person_partition(self, person_id: str) -> dict[str, Any]:
        """Export only the scopes and turns authorized for `person_id` for independent hosting."""
        pid = str(person_id or "").strip()
        person = self.get_person(pid)
        if person is None:
            raise KeyError(f"Unknown person_id: {pid}")
        authorized_turns: list[dict[str, Any]] = []
        scopes: set[str] = set()
        if self.sqlite_path.is_file():
            with self._connect_sqlite() as conn:
                rows = conn.execute(
                    """SELECT turn_id, scope_id, author_person_id, role, text, tool_notes_json, timestamp
                       FROM participant_turns
                       ORDER BY timestamp ASC, turn_id ASC"""
                ).fetchall()
            for r in rows:
                sid = str(r["scope_id"])
                if not scope_allows_viewer(sid, pid):
                    continue
                scopes.add(sid)
                authorized_turns.append(
                    {
                        "turn_id": str(r["turn_id"]),
                        "scope_id": sid,
                        "author_person_id": str(r["author_person_id"]),
                        "role": str(r["role"]),
                        "text": str(r["text"]),
                        "tool_notes": json.loads(r["tool_notes_json"] or "[]"),
                        "timestamp": str(r["timestamp"]),
                    }
                )
        quota = self.check_person_quota(pid)
        return {
            "schema_version": 1,
            "exported_at": _now_iso(),
            "person": person,
            "scopes": sorted(scopes),
            "turns": authorized_turns,
            "quota": {
                "max_turns_per_day": quota["max_turns_per_day"],
                "max_seconds_per_day": quota["max_seconds_per_day"],
            },
        }

    def import_person_partition(
        self,
        bundle: dict[str, Any],
        *,
        target_status: str = "independent",
    ) -> dict[str, Any]:
        """Import a portable person partition onto an independent host, enforcing scope membership."""
        if int(bundle.get("schema_version") or 0) != 1:
            raise ValueError("Unsupported partition bundle schema_version")
        person = bundle.get("person")
        if not isinstance(person, dict) or not str(person.get("person_id") or "").strip():
            raise ValueError("Partition bundle missing valid 'person' object")
        pid = str(person["person_id"]).strip()
        status = str(target_status or "independent").strip().lower()
        if status not in VALID_CLAIM_STATUSES:
            raise ValueError(f"Unsupported target_status: {status!r}")
        self.upsert_person(
            pid,
            str(person.get("display_name") or pid),
            phone_norm=str(person.get("phone_norm") or ""),
            claim_status=status,
            preferred_language=str(person.get("preferred_language") or ""),
            key_binding_id=str(person.get("key_binding_id") or ""),
            meta=person.get("meta") if isinstance(person.get("meta"), dict) else {},
        )
        imported = 0
        for turn in bundle.get("turns") or []:
            sid = str(turn.get("scope_id") or "").strip()
            if not scope_allows_viewer(sid, pid):
                raise PermissionError(f"bundle contains unauthorized scope {sid!r} for {pid!r}")
            self._ensure_sqlite()
            with self._connect_sqlite() as conn:
                conn.execute(
                    """INSERT OR REPLACE INTO participant_turns
                       (turn_id, scope_id, author_person_id, role, text, tool_notes_json, timestamp)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        str(turn["turn_id"]),
                        sid,
                        str(turn["author_person_id"]),
                        str(turn["role"]),
                        str(turn["text"]),
                        json.dumps(list(turn.get("tool_notes") or []), ensure_ascii=False),
                        str(turn.get("timestamp") or _now_iso()),
                    ),
                )
                conn.commit()
            imported += 1
        return {
            "person_id": pid,
            "claim_status": status,
            "turns_imported": imported,
        }

    async def async_close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
