"""The watcher's own cursor state: where it is in each mailbox/feed."""
from __future__ import annotations

import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), isolation_level=None)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS cursor (account TEXT, folder TEXT, uidvalidity INTEGER NOT NULL, "
            "uid INTEGER NOT NULL, PRIMARY KEY (account, folder))"
        )
        self.db.execute("CREATE TABLE IF NOT EXISTS place (name TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def get(self, name: str) -> str | None:
        row = self.db.execute("SELECT value FROM place WHERE name=?", (name,)).fetchone()
        return row and row[0]

    def set(self, name: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO place VALUES (?,?) ON CONFLICT (name) DO UPDATE SET value=excluded.value",
            (name, value),
        )

    def cursor(self, account: str, folder: str) -> dict[str, int] | None:
        row = self.db.execute(
            "SELECT uidvalidity, uid FROM cursor WHERE account=? AND folder=?",
            (account, folder),
        ).fetchone()
        return row and {"uidvalidity": row[0], "uid": row[1]}

    def advance(self, account: str, folder: str, uidvalidity: int, uid: int) -> None:
        self.db.execute(
            "INSERT INTO cursor VALUES (?,?,?,?) ON CONFLICT (account, folder) DO UPDATE SET "
            "uidvalidity=excluded.uidvalidity, uid=excluded.uid",
            (account, folder, uidvalidity, uid),
        )

    def close(self) -> None:
        self.db.close()
