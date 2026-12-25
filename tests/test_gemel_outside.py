"""Offline tests for the live Gemel coding being outside (`outsides/gemel/service.py`)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from outsides.gemel.service import GemelOutsideService, TRIAGE_MARKER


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
