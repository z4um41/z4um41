"""Tests for ZAUM's corporate Slack Agent Outside, link rules, release gate, and Prime-to-Prime approval."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest

from outsides.slack import (
    LinkRule,
    PrimeMessageApprovalError,
    PrimeMessageBroker,
    PrimeUser,
    ReleaseGate,
    SlackSecurityError,
    TrustedLinkPolicy,
    create_slack_app,
    validate_bot_token,
    verify_slack_signature,
)
from outsides.slack.security import build_draft_action_blocks


def _sign(secret: str, ts: str, body: bytes) -> str:
    basestring = f"v0:{ts}:".encode("utf-8") + body
    return "v0=" + hmac.new(secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()


def test_bot_token_only_enforcement():
    assert validate_bot_token("xoxb-123-456-abc").startswith("xoxb-")
    assert validate_bot_token("xoxe.xoxb-123-456-abc").startswith("xoxe.xoxb-")
    with pytest.raises(SlackSecurityError):
        validate_bot_token("xoxp-user-token-not-allowed")


def test_slack_signature_verification_and_replay_window():
    secret = "test-signing-secret"
    body = b'{"type":"url_verification","challenge":"abc"}'
    now = 1700000000
    sig = _sign(secret, str(now), body)
    assert verify_slack_signature(
        signing_secret=secret,
        timestamp=str(now),
        raw_body=body,
        signature=sig,
        now_ts=now + 10,
    )
    assert not verify_slack_signature(
        signing_secret=secret,
        timestamp=str(now - 600),
        raw_body=body,
        signature=_sign(secret, str(now - 600), body),
        now_ts=now,
    )
    assert not verify_slack_signature(
        signing_secret=secret,
        timestamp=str(now),
        raw_body=body,
        signature="v0=deadbeef",
        now_ts=now,
    )


def test_trusted_link_rules_reject_redos_and_filter_untrusted_urls():
    with pytest.raises(SlackSecurityError):
        TrustedLinkPolicy([
            LinkRule("bad-star", "github.com", "org/.*", "unbounded star rejected"),
        ])
    with pytest.raises(SlackSecurityError):
        TrustedLinkPolicy([
            LinkRule("bad-group", "github.com", "(ab){1,10}", "repeated group rejected"),
        ])
    with pytest.raises(SlackSecurityError):
        TrustedLinkPolicy([
            LinkRule("bad-bound", "github.com", "a{1,500}", "bound > 300 rejected"),
        ])

    policy = TrustedLinkPolicy([
        LinkRule(
            "gh-pr",
            "github.com",
            r"acme-corp/[A-Za-z0-9_.-]{1,80}/pull/[0-9]{1,7}",
            "Acme Corp pull requests",
        ),
    ])
    sanitized, hidden = policy.sanitize_text_links(
        "See https://github.com/acme-corp/widget/pull/42 and https://evil.example/phish and https://docs.tool.example/doc/1",
        tool_result_urls=("https://docs.tool.example/doc/1",),
    )
    assert "https://github.com/acme-corp/widget/pull/42" in sanitized
    assert "https://docs.tool.example/doc/1" in sanitized
    assert "evil.example" not in sanitized
    assert hidden == ["https://evil.example/phish"]


def test_release_gate_reroutes_unreleased_agent():
    gate = ReleaseGate(released_agents=("support-bot",), test_channel="C_TEST_ROOM")
    shadow = gate.resolve_destination(
        agent_name="new-agent",
        target_channel="C_PROD_GENERAL",
        text="Draft update",
        thread_ts="1700.123",
    )
    assert shadow["channel"] == "C_TEST_ROOM"
    assert shadow["rerouted"] == "C_PROD_GENERAL"
    assert "[shadow:new-agent -> C_PROD_GENERAL]" in (shadow["text"] or "")

    live = gate.resolve_destination(
        agent_name="support-bot",
        target_channel="C_PROD_GENERAL",
        text="Live update",
        thread_ts="1700.123",
    )
    assert live["channel"] == "C_PROD_GENERAL"
    assert live["rerouted"] is None
    assert live["thread_ts"] == "1700.123"


def test_prime_to_prime_approval_blocks_secrets_and_non_owners():
    alice = PrimeUser(key="alice", email="alice@acme.example", slack_user_id="U_ALICE", display_name="Alice")
    bob = PrimeUser(key="bob", email="bob@acme.example", slack_user_id="U_BOB", display_name="Bob")
    delivered: list[str] = []
    broker = PrimeMessageBroker(
        [alice, bob],
        allowed_domain="acme.example",
        deliver_fn=lambda d, s, r: (delivered.append(d.body) or "$evt-confirmed"),
    )

    with pytest.raises(PrimeMessageApprovalError):
        broker.propose(sender_email="alice@acme.example", recipient_email="bob@acme.example", body="token xoxb-12345678")

    draft = broker.propose(
        sender_email="alice@acme.example",
        recipient_email="bob@acme.example",
        body="Can we sync on the Q3 launch checklist?",
    )
    blocks = build_draft_action_blocks(action_id=draft.draft_id, summary="Send to Bob", preview=draft.body)
    assert len(blocks) == 2

    # Bob cannot approve Alice's outbound Prime message.
    with pytest.raises(PrimeMessageApprovalError):
        broker.decide(draft_id=draft.draft_id, actor_slack_user_id="U_BOB", action="zaum_confirm")

    # Alice confirms -> delivered once; second click is rejected as already finalized.
    res = broker.decide(draft_id=draft.draft_id, actor_slack_user_id="U_ALICE", action="zaum_confirm")
    assert res.status == "confirmed"
    assert res.matrix_event_id == "$evt-confirmed"
    assert delivered == ["Can we sync on the Q3 launch checklist?"]

    with pytest.raises(PrimeMessageApprovalError):
        broker.decide(draft_id=draft.draft_id, actor_slack_user_id="U_ALICE", action="zaum_skip")


def test_slack_outside_events_and_interactivity_flow():
    secret = "slack-secret-123"
    alice = PrimeUser(key="alice", email="alice@acme.example", slack_user_id="U_ALICE", display_name="Alice")
    bob = PrimeUser(key="bob", email="bob@acme.example", slack_user_id="U_BOB", display_name="Bob")
    broker = PrimeMessageBroker([alice, bob], allowed_domain="acme.example")
    draft = broker.propose(sender_email="alice@acme.example", recipient_email="bob@acme.example", body="Hello Bob")

    posts: list[dict] = []
    app = create_slack_app(
        signing_secret=secret,
        bot_token="xoxb-12345-valid",
        prime_broker=broker,
        on_dm_post=posts.append,
    )
    tc = TestClient(app)

    assert tc.get("/healthz").json()["outside"] == "slack"

    # URL verification challenge
    ts = str(int(time.time()))
    raw = json.dumps({"type": "url_verification", "challenge": "verify-me"}).encode("utf-8")
    r = tc.post(
        "/slack/events",
        content=raw,
        headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": _sign(secret, ts, raw)},
    )
    assert r.status_code == 200
    assert r.json() == {"challenge": "verify-me"}

    # App mention redirects privately to DM
    mention_raw = json.dumps({
        "type": "event_callback",
        "event_id": "Ev001",
        "event": {"type": "app_mention", "user": "U_ALICE", "channel": "C_ENG", "text": "<@U_BOT> summarize"},
    }).encode("utf-8")
    r = tc.post(
        "/slack/events",
        content=mention_raw,
        headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": _sign(secret, ts, mention_raw)},
    )
    assert r.status_code == 200
    assert r.json()["route"] == "dm_redirect"
    assert posts[-1]["channel"] == "D_U_ALICE"

    # Interactivity confirms Prime-to-Prime draft in DM only
    inter_payload = {
        "user": {"id": "U_ALICE"},
        "channel": {"id": "D_ALICE_DM"},
        "actions": [{"action_id": "zaum_confirm", "value": draft.draft_id}],
    }
    form_body = urlencode({"payload": json.dumps(inter_payload)}).encode("utf-8")
    r = tc.post(
        "/slack/interactivity",
        content=form_body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": _sign(secret, ts, form_body),
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"
