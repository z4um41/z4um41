"""Unit tests for the dedicated Google Workspace outside service daemon."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from outsides.common import ZaumAPIError
from outsides.google.service import GoogleOutsideService


class _FakeGoogleClient:
    def profile(self):
        return {"emailAddress": "owner@example.com"}


class _FakeOutside:
    def __init__(self, *, error: Exception | None = None, mail: int = 2, cal: int = 1):
        self.account = ""
        self._error = error
        self._mail = mail
        self._cal = cal

    async def _google(self):
        if self._error is not None:
            raise self._error
        return _FakeGoogleClient()

    async def poll_mail(self):
        return self._mail

    async def poll_calendar(self, calendar_id: str = "primary"):
        assert calendar_id == "primary"
        return self._cal


def test_google_outside_service_waiting_for_credential(tmp_path: Path):
    state_path = tmp_path / "google_outside.json"
    svc = GoogleOutsideService(
        _FakeOutside(error=ZaumAPIError(404, "not-found", "missing")),  # type: ignore[arg-type]
        state_path=state_path,
        tick_s=60.0,
    )
    snap = asyncio.run(svc.tick())
    assert snap["status"] == "waiting_for_credential"
    assert snap["ticks"] == 1
    assert json.loads(state_path.read_text(encoding="utf-8"))["status"] == "waiting_for_credential"


def test_google_outside_service_awake_and_counts(tmp_path: Path):
    state_path = tmp_path / "google_outside.json"
    outside = _FakeOutside(mail=3, cal=2)
    svc = GoogleOutsideService(outside, state_path=state_path, tick_s=60.0)  # type: ignore[arg-type]
    snap = asyncio.run(svc.tick())
    assert snap["status"] == "awake"
    assert snap["account"] == "owner@example.com"
    assert snap["mail_events_sent"] == 3
    assert snap["calendar_events_sent"] == 2
    assert snap["last_error"] is None
    assert json.loads(state_path.read_text(encoding="utf-8"))["account"] == "owner@example.com"
