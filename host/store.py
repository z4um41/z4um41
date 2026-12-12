"""SQLite registry for per-person isolated stacks and single-use onboarding sessions."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


class HostStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS people (
                person_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                invited_by TEXT NOT NULL,
                status TEXT NOT NULL,
                data_dir TEXT NOT NULL,
                api_port INTEGER NOT NULL UNIQUE,
                face_port INTEGER NOT NULL UNIQUE,
                synapse_port INTEGER NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                claimed_at TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS onboarding_sessions (
                session_id TEXT PRIMARY KEY,
                person_id TEXT NOT NULL REFERENCES people(person_id),
                caller_name TEXT NOT NULL,
                caller_phone TEXT,
                invited_by TEXT NOT NULL,
                token_sha256 TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                claimed_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sponsorships (
                guest_person_id TEXT PRIMARY KEY REFERENCES people(person_id),
                sponsor_id TEXT NOT NULL,
                monthly_limit_usd REAL NOT NULL,
                spent_usd REAL NOT NULL DEFAULT 0.0,
                local_models_only INTEGER NOT NULL DEFAULT 0,
                byok_enabled INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                updated_at TEXT NOT NULL
            )
            """
        )

    def close(self) -> None:
        self.conn.close()

    def allocate_ports(
        self,
        *,
        api_base: int = 18000,
        face_base: int = 18500,
        synapse_base: int = 19000,
    ) -> tuple[int, int, int]:
        row = self.conn.execute(
            "SELECT MAX(api_port) AS a, MAX(face_port) AS f, MAX(synapse_port) AS s FROM people"
        ).fetchone()
        if row is None or row["a"] is None:
            return api_base, face_base, synapse_base
        return int(row["a"]) + 1, int(row["f"]) + 1, int(row["s"]) + 1

    def create_person(
        self,
        *,
        person_id: str,
        display_name: str,
        invited_by: str,
        status: str,
        data_dir: str,
        api_port: int,
        face_port: int,
        synapse_port: int,
        created_at: str,
    ) -> dict[str, Any]:
        self.conn.execute(
            """
            INSERT INTO people (
                person_id, display_name, invited_by, status, data_dir,
                api_port, face_port, synapse_port, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (person_id, display_name, invited_by, status, data_dir, api_port, face_port, synapse_port, created_at),
        )
        rec = self.get_person(person_id)
        assert rec is not None
        return rec

    def get_person(self, person_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM people WHERE person_id = ?", (person_id,)).fetchone()
        return dict(row) if row is not None else None

    def list_people(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM people ORDER BY created_at ASC, person_id ASC").fetchall()
        return [dict(r) for r in rows]

    def update_status(self, person_id: str, status: str) -> None:
        self.conn.execute("UPDATE people SET status = ? WHERE person_id = ?", (status, person_id))

    def mark_person_claimed(self, person_id: str, claimed_at: str) -> None:
        self.conn.execute(
            "UPDATE people SET status = 'claimed', claimed_at = ? WHERE person_id = ?",
            (claimed_at, person_id),
        )

    def create_session(
        self,
        *,
        session_id: str,
        person_id: str,
        caller_name: str,
        caller_phone: str | None,
        invited_by: str,
        token_sha256: str,
        expires_at: str,
        created_at: str,
    ) -> dict[str, Any]:
        self.conn.execute(
            """
            INSERT INTO onboarding_sessions (
                session_id, person_id, caller_name, caller_phone, invited_by,
                token_sha256, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, person_id, caller_name, caller_phone, invited_by, token_sha256, expires_at, created_at),
        )
        rec = self.get_session(session_id)
        assert rec is not None
        return rec

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM onboarding_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def mark_session_claimed(self, session_id: str, claimed_at: str) -> bool:
        cur = self.conn.execute(
            "UPDATE onboarding_sessions SET claimed_at = ? WHERE session_id = ? AND claimed_at IS NULL",
            (claimed_at, session_id),
        )
        return cur.rowcount == 1

    def upsert_sponsorship(
        self,
        *,
        guest_person_id: str,
        sponsor_id: str,
        monthly_limit_usd: float,
        local_models_only: bool,
        updated_at: str,
    ) -> dict[str, Any]:
        self.conn.execute(
            """
            INSERT INTO sponsorships (
                guest_person_id, sponsor_id, monthly_limit_usd, spent_usd,
                local_models_only, byok_enabled, status, updated_at
            ) VALUES (?, ?, ?, 0.0, ?, 0, 'active', ?)
            ON CONFLICT(guest_person_id) DO UPDATE SET
                sponsor_id = excluded.sponsor_id,
                monthly_limit_usd = excluded.monthly_limit_usd,
                local_models_only = excluded.local_models_only,
                status = 'active',
                updated_at = excluded.updated_at
            """,
            (guest_person_id, sponsor_id, monthly_limit_usd, int(local_models_only), updated_at),
        )
        rec = self.get_sponsorship(guest_person_id)
        assert rec is not None
        return rec

    def get_sponsorship(self, guest_person_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM sponsorships WHERE guest_person_id = ?",
            (guest_person_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_sponsorships_by_sponsor(self, sponsor_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM sponsorships WHERE sponsor_id = ? ORDER BY guest_person_id ASC",
            (sponsor_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def set_sponsorship_spend(self, guest_person_id: str, spent_usd: float, updated_at: str) -> dict[str, Any]:
        self.conn.execute(
            "UPDATE sponsorships SET spent_usd = ?, updated_at = ? WHERE guest_person_id = ?",
            (spent_usd, updated_at, guest_person_id),
        )
        rec = self.get_sponsorship(guest_person_id)
        assert rec is not None
        return rec

    def set_sponsorship_byok(self, guest_person_id: str, byok_enabled: bool, updated_at: str) -> dict[str, Any]:
        self.conn.execute(
            "UPDATE sponsorships SET byok_enabled = ?, updated_at = ? WHERE guest_person_id = ?",
            (int(byok_enabled), updated_at, guest_person_id),
        )
        rec = self.get_sponsorship(guest_person_id)
        assert rec is not None
        return rec
