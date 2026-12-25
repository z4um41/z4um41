"""Offline tests for the live Gemel coding being outside (`outsides/gemel/service.py`)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from outsides.gemel.service import GemelOutsideService, TRIAGE_MARKER, _draft_triage, load_gemel_config


def _make_transport(
    *,
    issues: list[dict],
    readme_text: str = "# ZAUM\n\nTechnical intro with Markov blanket.\n",
    existing_comments: list[dict] | None = None,
    posted_comments: list[dict] | None = None,
) -> httpx.MockTransport:
    existing = existing_comments or []
    posted = posted_comments if posted_comments is not None else []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/issues"):
            return httpx.Response(200, json=issues)
        if request.method == "GET" and "/contents/README.md" in path:
            return httpx.Response(200, text=readme_text)
        if request.method == "GET" and path.endswith("/comments"):
            return httpx.Response(200, json=existing)
        if request.method == "POST" and path.endswith("/comments"):
            body = json.loads(request.content.decode("utf-8"))
            posted.append(body)
            return httpx.Response(201, json={"html_url": "https://github.com/example/repo/issues/86#issuecomment-1"})
        return httpx.Response(404, json={"message": f"unhandled {request.method} {path}"})

    return httpx.MockTransport(handler)


def test_gemel_config_loads_and_validates_explicitly():
    cfg = load_gemel_config()
    assert cfg["max_output_tokens"]["triage"] >= 2048
    assert cfg["models"]["anthropic"]
    assert cfg["models"]["openai"]
    assert cfg["witness_receipt_retries"] >= 1


def test_gemel_draft_triage_uses_config_limits_not_hardcoded_constants():
    cfg = load_gemel_config()
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Triage body"}]})

    out = asyncio.run(
        _draft_triage(
            repo="example/repo",
            issue={"number": 86, "title": "README", "body": "Simplify."},
            repo_context={},
            can_write_code=False,
            config=cfg,
            env={"ANTHROPIC_API_KEY": "test-key"},
            transport=httpx.MockTransport(handler),
        )
    )
    assert out == "Triage body"
    assert len(seen_payloads) == 1
    assert seen_payloads[0]["max_tokens"] == cfg["max_output_tokens"]["triage"]
    assert seen_payloads[0]["model"] == cfg["models"]["anthropic"]


def test_gemel_waits_gracefully_without_credentials(tmp_path: Path):
    svc = GemelOutsideService(
        None,
        repo="",
        app_id="",
        installation_id="",
        private_key_pem="",
        state_path=tmp_path / "gemel_outside.json",
        cursor_path=tmp_path / "state.json",
    )
    pulse = asyncio.run(svc.tick())
    assert pulse["schema"] == "zaum.pulse/v1"
    assert pulse["being"] == "gemel"
    assert pulse["side"] == "outside"
    assert pulse["status"] == "waiting_for_credential"
    assert pulse["config_source"] == "beings/gemel/runtime.json"
    assert pulse["last_error"] is None


def test_gemel_triages_issue_idempotently_and_posts_once(tmp_path: Path):
    posted_comments: list[dict] = []
    issues = [
        {
            "number": 86,
            "title": "Add a plain-language introduction to the README",
            "body": "Open README.md with a short plain-language summary.",
            "updated_at": "2026-12-25T03:00:00Z",
            "html_url": "https://github.com/example/repo/issues/86",
        },
        {
            "number": 85,
            "title": "Some PR",
            "pull_request": {"url": "https://api.github.com/repos/example/repo/pulls/85"},
            "updated_at": "2026-12-25T03:00:00Z",
        },
    ]
    transport = _make_transport(issues=issues, posted_comments=posted_comments)

    client = AsyncMock()
    client.post_dialogue = AsyncMock(return_value={"event_id": "$ev1"})
    client.record_witness_receipt = AsyncMock(return_value={"ok": True})

    svc = GemelOutsideService(
        client,
        repo="example/repo",
        app_id="12345",
        installation_id="67890",
        private_key_pem="fake-pem",
        state_path=tmp_path / "gemel_outside.json",
        cursor_path=tmp_path / "state.json",
        comment_issues=True,
        env={},
        transport=transport,
    )

    with patch("outsides.gemel.service.mint_github_app_token", new=AsyncMock(return_value="ghs_test_tok")):
        pulse1 = asyncio.run(svc.tick())
        pulse2 = asyncio.run(svc.tick())

    assert pulse1["status"] == "awake"
    assert pulse1["open_issues"] == 1
    assert pulse1["issues_triaged"] == 1
    assert pulse1["comments_posted"] == 1
    assert len(posted_comments) == 1
    assert TRIAGE_MARKER in posted_comments[0]["body"]
    assert "README.md" in posted_comments[0]["body"]
    client.post_dialogue.assert_awaited_once()
    client.record_witness_receipt.assert_awaited_once()

    # Second tick with identical updated_at is strictly idempotent.
    assert pulse2["comments_posted"] == 1
    assert len(posted_comments) == 1


def test_gemel_retries_transient_auth_receipt_failure(tmp_path: Path):
    cfg = {**load_gemel_config(), "witness_receipt_retries": 3, "witness_receipt_retry_delay_s": 0}
    client = AsyncMock()
    client.record_witness_receipt = AsyncMock(side_effect=[httpx.ConnectError("booting"), {"ok": True}])

    svc = GemelOutsideService(
        client,
        repo="example/repo",
        app_id="12345",
        installation_id="67890",
        private_key_pem="fake-pem",
        state_path=tmp_path / "gemel_outside.json",
        cursor_path=tmp_path / "state.json",
        config=cfg,
        env={},
    )
    asyncio.run(svc._record_auth_receipt("2026-12-25T04:00:00Z"))
    assert client.record_witness_receipt.await_count == 2
    assert svc._last_receipt_at == "2026-12-25T04:00:00Z"


def test_gemel_skips_comment_when_marker_already_present(tmp_path: Path):
    posted_comments: list[dict] = []
    issues = [
        {
            "number": 86,
            "title": "Add a plain-language introduction to the README",
            "body": "Simplify README.",
            "updated_at": "2026-12-25T03:00:00Z",
            "html_url": "https://github.com/example/repo/issues/86",
        }
    ]
    transport = _make_transport(
        issues=issues,
        existing_comments=[{"body": f"{TRIAGE_MARKER}\nAlready triaged"}],
        posted_comments=posted_comments,
    )
    svc = GemelOutsideService(
        None,
        repo="example/repo",
        app_id="12345",
        installation_id="67890",
        private_key_pem="fake-pem",
        state_path=tmp_path / "gemel_outside.json",
        cursor_path=tmp_path / "state.json",
        comment_issues=True,
        env={},
        transport=transport,
    )
    with patch("outsides.gemel.service.mint_github_app_token", new=AsyncMock(return_value="ghs_test_tok")):
        pulse = asyncio.run(svc.tick())

    assert pulse["status"] == "awake"
    assert pulse["comments_posted"] == 0
    assert posted_comments == []


def test_gemel_fails_loud_on_missing_config_keys(tmp_path: Path):
    with pytest.raises(ValueError, match="missing required keys"):
        with patch("outsides.gemel.service.runtime_config.being", return_value={"tick_s": 60}):
            load_gemel_config()
