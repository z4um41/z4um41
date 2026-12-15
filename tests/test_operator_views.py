"""Tests for operator setup status, model policy dial, and trusted link rules console (Batch 5)."""
from __future__ import annotations

from pathlib import Path
from starlette.testclient import TestClient

from host.app import create_host_app


def test_operator_setup_status_model_policy_and_html_console(tmp_path: Path):
    app = create_host_app(root_dir=tmp_path, admin_token="adm-test-token", base_domain="example.com")
    client = TestClient(app)
    headers = {"Authorization": "Bearer adm-test-token"}

    r_prov = client.post(
        "/v1/host/people",
        headers=headers,
        json={"person_id": "alice", "display_name": "Alice Ops", "invited_by": "founder"},
    )
    assert r_prov.status_code == 201

    # Update Alice's model policy dial
    r_pol = client.put(
        "/v1/host/people/alice/model-policy",
        headers=headers,
        json={"inside_model": "claude-sonnet", "outside_model": "claude-haiku", "cost_floor_mode": "balanced"},
    )
    assert r_pol.status_code == 200
    assert r_pol.json()["model_policy"]["cost_floor_mode"] == "balanced"

    # Invalid mode rejected cleanly
    r_bad = client.put(
        "/v1/host/people/alice/model-policy",
        headers=headers,
        json={"cost_floor_mode": "invalid-tier"},
    )
    assert r_bad.status_code == 422

    # Initially missing required connectors
    r_status = client.get("/v1/host/operator/setup-status", headers=headers)
    assert r_status.status_code == 200
    people = r_status.json()["people"]
    assert len(people) == 1
    assert people[0]["person_id"] == "alice"
    assert people[0]["ready"] is False
    assert set(people[0]["missing_connectors"]) == {"google", "slack"}

    # Once connectors are connected, Alice flips to ready
    app.state.connected_connectors["alice"] = ["google", "slack"]
    app.state.trusted_link_patterns.append("https://docs.example.com/*")
    r_html = client.get("/v1/host/operator/console", headers=headers)
    assert r_html.status_code == 200
    assert "Alice Ops" in r_html.text
    assert "balanced" in r_html.text
    assert "https://docs.example.com/*" in r_html.text
    assert "Ready" in r_html.text
