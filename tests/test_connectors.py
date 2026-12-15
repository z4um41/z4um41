"""Tests for the generic OAuth & Outside Connector Hub (api/connectors.py)."""
from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import pytest

from api import connectors, ui
from api.problems import Failure


class _FakeCustody:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}

    async def list_credentials(self, being: str | None = None):
        out = []
        for (b, name), rec in self.items.items():
            if being is None or b == being:
                out.append({
                    "being": b,
                    "name": name,
                    "version": rec["version"],
                    "provider": rec["provider"],
                    "kind": rec["kind"],
                    "created_at": "2026-12-14T00:00:00+00:00",
                })
        return out

    async def put_credential(self, being: str, name: str, body):
        prev = self.items.get((being, name))
        cur_v = prev["version"] if prev else 0
        assert body.expected_version == (cur_v if cur_v > 0 else None)
        new_v = cur_v + 1
        self.items[(being, name)] = {
            "version": new_v,
            "provider": body.provider,
            "kind": body.kind,
            "value": body.value,
        }
        return {"name": name, "version": new_v, "receipt_event_id": "$rec1"}

    async def delete_credential(self, being: str, name: str, *, operation: str | None = None) -> bool:
        return self.items.pop((being, name), None) is not None


def test_list_connectors_and_unconfigured_guard():
    custody = _FakeCustody()
    items = asyncio.run(connectors.list_connectors(custody, env={}))
    by_id = {c["id"]: c for c in items}
    assert set(by_id) >= {"google", "github", "slack", "notion", "granola", "mcp", "imap"}
    assert by_id["google"]["configured"] is False
    assert by_id["google"]["connected"] is False
    assert "GOOGLE_OAUTH_CLIENT_ID" in by_id["google"]["missing_env"]

    with pytest.raises(Failure) as exc:
        connectors.start_connect("google", callback_url="https://app.example.com/me/google/callback", signing_key=b"k", env={})
    assert exc.value.status == 400


def test_google_oauth_pkce_roundtrip_and_disconnect():
    custody = _FakeCustody()
    env = {"GOOGLE_OAUTH_CLIENT_ID": "cid-123", "GOOGLE_OAUTH_CLIENT_SECRET": "csec-456"}
    key = b"test-signing-key-32-bytes-long!!"

    started = connectors.start_connect(
        "google",
        callback_url="https://app.example.com/me/google/callback",
        signing_key=key,
        return_scheme="zaum",
        env=env,
    )
    parsed = urlparse(started["authorize_url"])
    qs = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert qs["client_id"] == ["cid-123"]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["access_type"] == ["offline"]
    state = qs["state"][0]

    captured: dict = {}

    async def fake_post(url: str, form: dict, headers: dict):
        captured["url"] = url
        captured["form"] = form
        return {"access_token": "ya29.test", "refresh_token": "1//refresh-test", "scope": "gmail.readonly"}

    done = asyncio.run(
        connectors.finish_callback(
            "google",
            code="auth-code-xyz",
            state=state,
            callback_url="https://app.example.com/me/google/callback",
            custody_store=custody,  # type: ignore[arg-type]
            signing_key=key,
            env=env,
            http_post=fake_post,
        )
    )
    assert done["status"] == "connected"
    assert done["version"] == 1
    assert done["return_scheme"] == "zaum"
    assert "code_verifier" in captured["form"]
    assert ("google", "google-oauth") in custody.items
    assert custody.items[("google", "google-oauth")]["value"]["refresh_token"] == "1//refresh-test"

    # Tampered state must be rejected
    with pytest.raises(Failure) as bad:
        connectors.verify_state(state + "tamper", key)
    assert bad.value.status == 400

    # Disconnect removes credential cleanly
    disc = asyncio.run(connectors.disconnect_connector("google", custody))  # type: ignore[arg-type]
    assert disc == {"connector_id": "google", "disconnected": True}
    assert ("google", "google-oauth") not in custody.items


def test_owner_console_html_renders_connectors_section():
    html = ui.render_console_html(None).body.decode("utf-8")
    assert "Connectors (Outsides)" in html
    assert "/v1/connectors/" in html


def test_isolated_watcher_supervisor_keeps_healthy_watchers_running():
    from outsides.common.watchers import IsolatedWatcherSupervisor

    sup = IsolatedWatcherSupervisor()
    ran: list[str] = []

    async def google_ok():
        ran.append("google")

    async def notion_boom():
        raise RuntimeError("notion token expired")

    async def slack_ok():
        ran.append("slack")

    sup.register("google", google_ok)
    sup.register("notion", notion_boom)
    sup.register("slack", slack_ok)

    res = asyncio.run(sup.tick_all())
    assert set(ran) == {"google", "slack"}
    assert res["google"]["ok"] is True
    assert res["slack"]["ok"] is True
    assert res["notion"]["ok"] is False
    assert res["notion"]["status"] == "degraded"

    snap = sup.health_snapshot()
    assert snap["notion"]["consecutive_failures"] == 1
    assert "notion token expired" in snap["notion"]["last_error"]
    assert snap["google"]["status"] == "ok"
