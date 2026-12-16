"""Tests for Living Owner Dossier, grounded self-knowledge, safe repo reader, and GitHub issue filing."""
from __future__ import annotations

import asyncio
from pathlib import Path
import httpx
import pytest

from outsides.face.brain import PersonalFaceBrain
from outsides.face.dossier import (
    OwnerDossierStore,
    create_github_issue,
    load_self_knowledge,
    read_repo_file,
)


def test_owner_dossier_blank_portrait_and_trust_but_verify(tmp_path: Path):
    store = OwnerDossierStore(memory_dir=tmp_path)
    prompt = store.render_prompt_section()
    assert "[unknown]" in prompt
    assert "Trust, but verify" in prompt
    assert "Never be nosy" in prompt

    # Confirmed update persists
    res1 = store.update_field("name", "Alex", status="confirmed")
    assert res1["action"] == "updated"
    assert store.fields["name"]["status"] == "confirmed"

    # Inferred contradictory update must NOT overwrite confirmed value
    res2 = store.update_field("name", "Alice", status="inferred")
    assert res2["action"] == "held_for_confirmation"
    assert store.fields["name"]["value"] == "Alex"
    assert store.fields["name"]["candidate_value"] == "Alice"

    # Reload from disk preserves both confirmed value and candidate
    reloaded = OwnerDossierStore(memory_dir=tmp_path)
    assert reloaded.fields["name"]["value"] == "Alex"
    assert reloaded.fields["name"]["candidate_value"] == "Alice"


def test_face_brain_injects_readme_pair_identity_and_preserves_dossier_on_conv_reset(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, provider="none")
    brain.dossier.update_field("preferred_address", "Sam", status="confirmed")

    system = brain._build_system_prompt(())
    assert "prime pair" in system
    assert "Matrix bio" in system
    assert "Memory primitives:" in system
    assert "README.md" in system
    assert "Living Owner Dossier" in system
    assert "Sam [confirmed]" in system

    # Conversation reset keeps Living Owner Dossier intact
    brain.reset_conversation()
    assert brain.dossier.fields["preferred_address"]["value"] == "Sam"

    # Full memory reset clears dossier back to blank template
    brain.reset_memory()
    assert brain.dossier.fields["preferred_address"]["status"] == "unknown"


def test_load_self_knowledge_and_safe_repo_reader():
    knowledge = load_self_knowledge(side_role="Face Outside", pair_name="prime", env={})
    assert "Face Outside" in knowledge
    assert "System Overview (from deployment README.md)" in knowledge
    assert "Active Capabilities" in knowledge

    readme = read_repo_file("README.md", max_chars=200)
    assert readme["path"] == "README.md"
    assert len(readme["content"]) > 20

    for forbidden in (".env", "../etc/passwd", "credentials/owner-token", "deploy/gcp/secrets.tf"):
        with pytest.raises(ValueError):
            read_repo_file(forbidden)


def test_create_github_issue_via_mock_transport():
    captured: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["auth"] = req.headers.get("authorization")
        return httpx.Response(201, json={"number": 42, "html_url": "https://github.com/org/repo/issues/42", "title": "Fix barge-in"})

    transport = httpx.MockTransport(handler)
    issue = asyncio.run(
        create_github_issue(
            "Fix barge-in",
            "Opening word dropped on interruption.",
            labels=["voice"],
            repo="org/repo",
            token="ghp_test_token",
            transport=transport,
        )
    )
    assert issue["number"] == 42
    assert captured["url"] == "https://api.github.com/repos/org/repo/issues"
    assert captured["auth"] == "Bearer ghp_test_token"



def test_create_github_issue_via_github_app_ephemeral_token():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    calls: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append({"url": str(req.url), "auth": req.headers.get("authorization")})
        if req.url.path == "/app/installations/998877/access_tokens":
            return httpx.Response(201, json={"token": "ghs_ephemeral_install_tok"})
        if req.url.path == "/repos/org/repo/issues":
            return httpx.Response(201, json={"number": 7, "html_url": "https://github.com/org/repo/issues/7", "title": "Self-filed"})
        raise AssertionError(f"Unexpected URL: {req.url}")

    env = {
        "APP_GITHUB_REPO": "org/repo",
        "GITHUB_APP_ID": "123456",
        "GITHUB_APP_INSTALLATION_ID": "998877",
        "GITHUB_APP_PRIVATE_KEY": pem,
    }
    issue = asyncio.run(
        create_github_issue(
            "Self-filed",
            "Filed using a 1-hour GitHub App installation token.",
            env=env,
            transport=httpx.MockTransport(handler),
        )
    )
    assert issue["number"] == 7
    assert len(calls) == 2
    assert calls[0]["url"].endswith("/app/installations/998877/access_tokens")
    assert calls[0]["auth"].startswith("Bearer ")
    assert calls[1]["auth"] == "Bearer ghs_ephemeral_install_tok"
