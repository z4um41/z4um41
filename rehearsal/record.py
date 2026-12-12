"""A runtime's rehearsal record (scripted-mock-tools, ratified 2026-11-15).

The model API records each scripted model call (models.rehearsal_steps). Each runtime appends what happened on its
side to one JSON Lines file: the causal input of a turn, every tool call with its fixture result, and every simulated
outcome (a message not delivered, a schedule not made). Every line carries the rehearsal id and the side, and is
labelled a rehearsal. Lines are only appended, each flushed to disk before the runtime goes on.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class Record:
    def __init__(self, path: Path, rehearsal_id: int, side: str) -> None:
        if type(rehearsal_id) is not int or rehearsal_id <= 0:
            raise ValueError("a rehearsal record needs the rehearsal's id")
        self.path, self.rehearsal_id, self.side = Path(path), rehearsal_id, side
        self.seq = sum(1 for _ in self.path.open(encoding="utf-8")) if self.path.exists() else 0

    def write(self, kind: str, **data) -> dict:
        line = {"label": "rehearsal", "rehearsal": self.rehearsal_id, "side": self.side, "seq": self.seq,
                "at": datetime.now(timezone.utc).isoformat(), "kind": kind, **data}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.seq += 1
        return line

    def lines(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
